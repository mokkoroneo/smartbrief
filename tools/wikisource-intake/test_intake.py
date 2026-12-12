import copy
import json
from pathlib import Path
import tempfile
from threading import Event, Thread
import unittest
from unittest.mock import patch

from cli import extract, main
from extract import validate_body
from mediawiki import MediaWiki, Rejected, decode_json, sha256


def pin(title, pageid):
    return {"title": title, "pageid": pageid, "revid": pageid + 10}


def response(reference, body, quality=None):
    page = reference | {"revisions": [{"revid": reference["revid"],
                                       "slots": {"main": {"content": body}}}]}
    if quality is not None:
        page["proofread"] = {"quality": quality}
    return {"query": {"pages": [page]}}


class IntakeTest(unittest.TestCase):
    def setUp(self):
        self.root = pin("Die Fabel", 1)
        self.index = pin("Index:Fabel", 2)
        self.page = pin("Seite:Fabel.jpg", 3)
        self.manifest = {"language": "de", "root": self.root, "index": self.index, "pages": [self.page]}
        self.root_response = response(self.root, "{{SeitePR|1|Fabel.jpg|fabel}}")
        self.index_response = response(self.index, "[[Seite:Fabel.jpg]]")

    def de(self, body):
        return extract(self.manifest, [self.root_response], [self.index_response],
                       [response(self.page, body, 4)])

    def test_section_excludes_adjacent_work(self):
        text = ('<noinclude><pagequality level="4" /></noinclude>'
                '<section begin=other />Andere Fabel<section end=other />'
                '<section begin=fabel />Thüre.\n\n<poem>Zeile\nZwei</poem><section end=fabel />')
        self.assertEqual(self.de(text)[0].decode(), "Thüre.\n\nZeile\nZwei\n")

    def test_content_rejections(self):
        for text, reason in [("{{Fremd|Wort}}", "unknown_template"), ("Wort\ufffd", "invalid_character"),
                             ("Wort\x00", "invalid_character"), ("Wort\r", "invalid_character"),
                             ("Wort\t", "invalid_character"),
                             ("Wort\ufeff", "invalid_character"), ("<section begin=other />", "adjacent_work")]:
            with self.subTest(text=text), self.assertRaisesRegex(Rejected, reason):
                self.de('<noinclude><pagequality level="4" /></noinclude>'
                        f'<section begin=fabel />{text}<section end=fabel />')

    def test_missing_duplicate_and_revision_mismatch(self):
        data = response(self.page, "Wort", 4)
        wrong_revision = copy.deepcopy(data)
        wrong_revision["query"]["pages"][0]["revisions"][0]["revid"] += 1
        for responses, reason in [([], "missing_page"), ([data, data], "duplicate_page"),
                                  ([wrong_revision], "revision_mismatch")]:
            with self.subTest(reason=reason), self.assertRaisesRegex(Rejected, reason):
                extract(self.manifest, [self.root_response], [self.index_response], responses)

    def test_scalar_limit_and_invalid_utf8(self):
        self.assertEqual(len(validate_body("😀" * 54_998 + "\n").decode()), 54_999)
        with self.assertRaisesRegex(Rejected, "character_limit"):
            validate_body("😀" * 54_999 + "\n")
        with self.assertRaises(UnicodeDecodeError):
            decode_json(b'{"x":"\xff"}')
        with self.assertRaisesRegex(Rejected, "invalid_character"):
            decode_json(b'\xef\xbb\xbf{}')

    def test_quarantine_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            documents = {"manifest": self.manifest, "root-response": self.root_response,
                         "index-response": self.index_response, "page-response": {"query": {"pages": []}}}
            args = []
            for key, value in documents.items():
                path = tmp / (key + ".json")
                path.write_bytes(json.dumps(value).encode())
                args.extend(("--" + key, str(path)))
            output = tmp / "out"
            with patch("sys.stderr"), self.assertRaises(SystemExit) as invocation:
                main(args + ["--output", str(output)])
            self.assertEqual(invocation.exception.code, 2)
            self.assertFalse((output / "source.txt").exists())
            self.assertEqual(json.loads((output / "manifest.json").read_bytes())["reason"], "missing_page")

    def test_russian_variant_boundaries_and_caveat_binding(self):
        root = pin("Сказка", 1)
        index = pin("Индекс:Сказка", 2)
        left = pin("Страница:Сказка/1", 3)
        right = pin("Страница:Сказка/2", 4)
        manifest = {"language": "ru", "root": root, "index": index, "pages": [left, right]}
        base = [[response(root, '<pages index="Сказка" from="1" to="2" />')],
                [response(index, "Сказка")]]
        scans = [response(left, "{{ВАР2|Слово {{Перенос|двѣ|ри}}|Современный текст}}", 4),
                 response(right, "{{ВАР2|{{Перенос2|двѣ|ри}} и {{Опечатка|чрезъ|через|О1}} ь.|Иное}}", 3)]
        with self.assertRaisesRegex(Rejected, "unapproved_caveat"):
            extract(manifest, *base, scans)
        expected = "Слово двѣри и чрезъ ь.\n".encode()
        identity = {"pageid": 4, "revid": 14}
        manifest["approved_caveats"] = {
            "root": {"pageid": 1, "revid": 11}, "sha256": sha256(expected),
            "items": [identity | {"reason": "proofread_level_3"},
                      identity | {"reason": "isolated_soft_sign", "count": 1}],
        }
        self.assertEqual(extract(manifest, *base, scans)[0], expected)
        manifest["approved_caveats"]["sha256"] = "0" * 64
        with self.assertRaisesRegex(Rejected, "unapproved_caveat"):
            extract(manifest, *base, scans)
        scans[1] = response(right, "{{ВАР2|{{Перенос2|две|ри}} иное.|Иное}}", 3)
        with self.assertRaisesRegex(Rejected, "split_boundary_mismatch"):
            extract(manifest, *base, scans)


class Clock:
    instant = 0

    def now(self):
        return self.instant

    def sleep(self, seconds):
        self.instant += seconds


class MediaWikiTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.sent = []
        self.status = 200
        self.entered = Event()
        self.release = Event()
        self.block = False
        state = patch.multiple(MediaWiki, _last_read=None, _stopped=None)
        state.start()
        self.addCleanup(state.stop)

    def connect(self, host, timeout):
        test = self

        class Connection:
            def request(self, method, path, headers):
                test.sent.append((host, test.clock.now(), method, path, headers["User-Agent"]))

            def getresponse(self):
                return self

            @property
            def status(self):
                return test.status

            def getheader(self, name):
                return {"Retry-After": "120", "Location": "https://example.invalid/"}[name]

            def read(self):
                if test.block and len(test.sent) == 1:
                    test.entered.set()
                    if not test.release.wait(2):
                        raise RuntimeError("test did not release first read")
                test.clock.sleep(2)
                return b'{"batchcomplete":true}'

            def close(self):
                pass

        return Connection()

    def client(self):
        return MediaWiki("IntakeTest/1", connect=self.connect, clock=self.clock.now, sleep=self.clock.sleep)

    def test_global_serialization_and_read_to_send_gap(self):
        clients = [self.client(), self.client()]
        self.block = True
        second_entered = Event()
        errors = []

        def get(client, language):
            try:
                if language == "de":
                    second_entered.set()
                client.get(language, {"action": "query"})
            except Exception as error:
                errors.append(error)

        first = Thread(target=get, args=(clients[0], "fr"))
        second = Thread(target=get, args=(clients[1], "de"))
        first.start()
        try:
            self.assertTrue(self.entered.wait(2))
            second.start()
            self.assertTrue(second_entered.wait(2))
            self.assertFalse(MediaWiki._lock.acquire(blocking=False))
            self.assertEqual(len(self.sent), 1)
        finally:
            self.release.set()
            first.join()
            if second.ident is not None:
                second.join()
        self.assertEqual(errors, [])
        self.assertEqual(self.sent, [
            ("fr.wikisource.org", 0, "GET", "/w/api.php?action=query", "IntakeTest/1"),
            ("de.wikisource.org", 7, "GET", "/w/api.php?action=query", "IntakeTest/1"),
        ])

    def test_429_503_stop_and_record_retry_after(self):
        for status in (429, 503):
            with self.subTest(status=status), patch.multiple(MediaWiki, _stopped=None, _last_read=None):
                self.status = status
                self.sent.clear()
                client = self.client()
                with self.assertRaisesRegex(Rejected, f"mediawiki_http:{status}"):
                    client.get("fr", {})
                self.assertEqual(client.events, [{"language": "fr", "status": status, "retry_after": "120"}])
                with self.assertRaisesRegex(Rejected, "mediawiki_stopped"):
                    self.client().get("ru", {})
                self.assertEqual(len(self.sent), 1)

    def test_redirect_and_server_error_have_no_followup(self):
        client = self.client()
        for status in (302, 500):
            self.status = status
            self.sent.clear()
            with self.subTest(status=status), self.assertRaisesRegex(Rejected, f"mediawiki_http:{status}"):
                client.get("fr", {})
            self.assertEqual(len(self.sent), 1)
