"""Offline fixtures matching the pinned SeitePR and ДО aggregate renders."""

import unittest

from archive import TEMPLATE_EXTRACTOR_VERSION
from cli import extract
from mediawiki import Rejected, sha256
from test_intake import pin, response


DE_HEADER = """{{Textdaten
|AUTOR=[[Ein Autor]]
|TITEL=Die Fabel
|INDEXSEITE=Fabel
|BEARBEITUNGSSTAND=fertig
}}
"""
RU_HEADER = """{{Отексте
|НАЗВАНИЕ=[[Сказка|Сказка{{ЕДО|.|}}]]
|АВТОР=[[Автор|{{И!}}ван{{ъ}} Серг{{е}}евич{{ъ}}]]
|СОДЕРЖАНИЕ=[[Сборник/{{ЕДО}}/I|Том{{ъ}} I]]
|СЛЕДУЮЩИЙ=[[Сборник/Другой|Друг{{и}}й]]
|ЛИЦЕНЗИЯ=PD-old
}}
"""
HIDDEN = '<span style="display:none;"></span>'


def fixture(language, scans, html, *, before=None, after="", quality=4, title=None, label="",
            approved=None, changed_render=None):
    de = language == "de"
    root = pin(title or ("Die Fabel" if de else "Сказка (ДО)"), 1)
    index = pin("Index:Fabel" if de else "Индекс:Сказка", 2)
    pages, responses = [], []
    refs = []
    for i, text in enumerate(scans, 1):
        name = f"Seite:Fabel {i}.jpg" if de else f"Страница:Сказка/{i}"
        scan = pin(name, i + 2) | {"proofread_level": quality}
        pages.append(scan)
        responses.append(response(scan, f'<noinclude><pagequality level="{quality}" /></noinclude>' + text, quality))
        if de:
            refs.append("{{SeitePR|" + str(i) + f"|Fabel_{i}.jpg" + label + "}}")
            marker = (f'<span class="PageNumber" id="Seite_{i}">[<b>'
                      f'<a class="prp-pagequality-4" title="{name}">{i}</a></b>]</span>')
        else:
            marker = (f'<span class="pagenumber" data-page-name="{name}" data-page-index="{i}" '
                      f'data-page-number="{i}" data-page-quality="{quality}">[{i}]</span>')
        if html is not None:
            html = html.replace(f"@{i}@", marker)
    if de:
        raw = (before or DE_HEADER) + "{{BlockSatzStart}}\n" + "\n".join(refs) + "\n{{BlockSatzEnd}}" + after
    else:
        raw = (before or RU_HEADER) + f'<pages index="Сказка" from=1 to={len(scans)} />' + after
    manifest = dict(language=language, root=root, index=index, pages=pages,
                    extractor_version=TEMPLATE_EXTRACTOR_VERSION)
    if approved:
        manifest["approved_caveats"] = approved
    render = None if html is None else root | {
        "wikitext": raw, "text": '<div class="prp-pages-output">' + html + '</div>'}
    if changed_render:
        render.update(changed_render)
    return extract(manifest, [response(root, raw)], [response(index, "Index")], responses, render)[0].decode()


class GermanFixedTest(unittest.TestCase):
    def test_grimm_numbered_heading_and_edition_links(self):
        before = DE_HEADER.replace("|TITEL", "|QUELLE={{GBS|2kAJAAAAQAAJ}}\n|AUFLAGE=7. <br />Auflage\n"
                                   "|SONSTIGES=seit 1819: KHM 27\n|ERSCHEINUNGSJAHR=1857\n|TITEL")
        before += "{{KHM|Die Fabel}}\n"
        after = ("\n{{Andere Version|Die Fabel (1819)|Ausgabe 1819}}\n{{Andere Version|---}}\n"
                 "{{Andere Version|Kinder- und Haus-Märchen Band 3 (1856)/Anmerkungen#27|Kommentar 1856}}"
                 "\n[[Kategorie:Märchen]]\n[[fr:La Fable]]")
        scan = "{{LineCenterSize|100|20|'''27.<br />Die Fabel.'''}}\n\nEs war."
        html = "@1@<div><b>27.<br/>Die Fabel.</b></div><p>Es war.</p>"

        def tale(prefix=before, suffix=after):
            return fixture("de", [scan], html, title="Die Fabel (1857)", before=prefix, after=suffix)

        self.assertEqual(tale(), "27.\nDie Fabel.\n\nEs war.\n")
        for bad in ("{{GBS|1|2}}", "{{Unbekannt}}", "{{GBS|{{GBS|2kAJAAAAQAAJ}}}}"):
            with self.subTest(bad=bad), self.assertRaises(Rejected):
                tale(prefix=before.replace("{{GBS|2kAJAAAAQAAJ}}", bad))
        with self.assertRaisesRegex(Rejected, "invalid_tale_identity"):
            tale(prefix=before.replace("KHM|Die Fabel", "KHM|Andere"))
        for bad in ("Ausgabe 1820", "Kommentar 1820", "{{Vorlage}}"):
            with self.subTest(bad=bad), self.assertRaises(Rejected):
                tale(suffix=after.replace("Ausgabe 1819", bad))
        with self.assertRaisesRegex(Rejected, "invalid_edition_link"):
            tale(suffix=after.replace("#27", "#28"))

    def test_heading_rule_signature_and_labelled_page(self):
        text = ("<section begin=other />Fremd<section end=other />"
                "<section begin=a />{{Center|'''Die Fabel.'''}}\n\nWort.\n{{Linie}}\n{{Right|mz.}}"
                "<section end=a />")
        html = '@1@ <div><b>Die Fabel.</b></div><p>Wort.</p><hr style="width:5em;"/><div>mz.</div>'
        self.assertEqual(fixture("de", [text], html, label="|a"), "Die Fabel.\n\nWort.\n\nmz.\n")

    def test_przu_preserves_paragraph_across_scans(self):
        nav = "{{Navigation2\n|AUTOR=Autor\n|KAPITEL=Die Fabel\n|STATUS=fertig\n}}\n"
        scans = ["{{LineCenterSize|120|18|'''Die Fabel.'''}}\nEnde.\n\n{{PRZU}}",
                 "Anfang.\n\n{{center|*}}"]
        html = "@1@<div>Die Fabel.</div><p>Ende.</p><p>" + HIDDEN + "@2@ Anfang.</p><div>*</div>"
        self.assertEqual(fixture("de", scans, html, before=nav), "Die Fabel.\n\nEnde.\n\nAnfang.\n")
        for changed in (html.replace(HIDDEN, ""), html.replace("</p><p>", " "), html.replace("@2@", "@1@")):
            with self.subTest(changed=changed), self.assertRaises(Rejected):
                fixture("de", scans, changed, before=nav)

    def test_cref_and_plain_note_must_match_render(self):
        text = "Degen{{CRef||''Vorlage:'' De-}} ergriffen<ref>''Hinweis''.</ref>."
        html = ('@1@<p>Degen<sup class="reference">[1]</sup> ergriffen<sup class="reference">[2]</sup>.</p>'
                '<h2>Anmerkungen (Wikisource)</h2><ol class="references">'
                '<li>↑ <span class="reference-text"><i>Vorlage:</i> De-</span></li>'
                '<li>↑ <span class="reference-text"><i>Hinweis</i>.</span></li></ol>')
        self.assertEqual(fixture("de", [text], html), "Degen ergriffen.\n")
        for changed in (html.replace("De-", "Do-"), html.replace("[2]", "[1]"),
                        html.replace("</ol>", "<li>Extra</li></ol>"), html.replace("Degen", "")):
            with self.subTest(changed=changed), self.assertRaises(Rejected):
                fixture("de", [text], changed)

    def test_unconfirmed_arguments_and_nesting_are_rejected(self):
        for bad in ("{{center|}}", "{{Center|x=1}}", "{{Right|x|2em}}", "{{Linie|5}}", "X{{linie}}",
                    "{{PRZU|Wort}}", "\n\n{{PRZU}}", "{{Center|{{Right|Wort}}}}", "{{Unbekannt|Wort}}",
                    "{{LineCenterSize|x|18|'''Die Fabel.'''}}", "{{Center|{{Seite|2}}Text}}",
                    "Degen{{CRef|WS|''Vorlage:'' De-}}", "Degen{{CRef||''Vorlage:'' Do-}}",
                    "{{Center|Degen{{CRef||''Vorlage:'' De-}}}}", "<ref>{{Unbekannt}}</ref>",
                    "Degen{{CRef||Annotation}}", "Degen{{CRef||''Vorlage:'' De-|name}}"):
            with self.subTest(bad=bad), self.assertRaises(Rejected):
                fixture("de", ["Text\n\n" + bad], "@1@<p>Text</p>")

    def test_contiguous_printed_numbers_and_delimited_scope(self):
        scans = ["Vor {{Seite|2}} Ort."]
        html = '@1@<p>Vor <span class="PageNumber" id="Seite_2">[2]</span> Ort.</p>'
        self.assertEqual(fixture("de", scans, html), "Vor Ort.\n")
        with self.assertRaisesRegex(Rejected, "printed_page_order"):
            fixture("de", ["Vor {{Seite|3}} Ort."], html)
        for after in ("\nNachbar", "{{Unbekannt}}", "{{SeitePR|3|Anders.jpg}}"):
            with self.subTest(after=after), self.assertRaises(Rejected):
                fixture("de", scans, html, after=after)
        with self.assertRaisesRegex(Rejected, "proofread_level"):
            fixture("de", scans, html, quality=3)


class RussianFixedTest(unittest.TestCase):
    def test_article_only_accepts_quote_corrections_bound_to_both_readings(self):
        before = '{{Остатье\n|КАЧЕСТВО=3\n}}\n<div class="text">\n'
        after = ('\n</div>\n{{^|1em}}\n{{PD-old}}\n'
                 '{{КатегорииСтатей|Николая Васильевича Гоголя\u200e|ТИП=журнал|ВИД=проза}}')
        text = ('<div align="center" style="margin-top: 10ex; margin-bottom: 1ex; font-weight: bold; '
                'font-size: 200%;">{{razr|КОЛЯСКА}}.</div>\n\n<div align="center" style="margin-top: 1ex; '
                'margin-bottom: 2ex; font-weight: bold;">{{razr|ПОВЕСТЬ}}.</div>\n\n'
                '{{опечатка|»Что|«Что|О1}} сто{{акут}}итъ?\n\n{{br|{{sc|Н. Гоголь.}}}}')
        html = ('@1@<div>КОЛЯСКА.</div><div>ПОВЕСТЬ.</div><p><span class="error2" '
                'title="Исправлена очевидная опечатка (было: »Что)">«Что</span> сто&#x301;итъ?</p>'
                '<div>Н. Гоголь.</div>')

        def article(scan=text, rendered=html, prefix=before, suffix=after):
            return fixture("ru", [scan], rendered, before=prefix, after=suffix, title="Сборник/ДО/Коляска")

        self.assertEqual(article(), "КОЛЯСКА.\n\nПОВЕСТЬ.\n\n»Что сто\u0301итъ?\n\nН. Гоголь.\n")
        for changed in ("«Кто", "»Что", "«Что|ещё"):
            with self.subTest(changed=changed), self.assertRaises(Rejected):
                article(scan=text.replace("«Что", changed))
        for changed in (html.replace("»Что", "»Кто"), html.replace("«Что", "«Кто"),
                        html.replace("error2", "error1")):
            with self.subTest(changed=changed), self.assertRaises(Rejected):
                article(rendered=changed)
        for changed in (text.replace("О1", "О2"), text.replace("акут", "акут|1"),
                        text.replace("КОЛЯСКА", "НОСЪ"), text.replace("Н. Гоголь.", "{{чужое}}")):
            with self.subTest(changed=changed), self.assertRaises(Rejected):
                article(scan=changed)
        with self.assertRaisesRegex(Rejected, "invalid_article_header"):
            article(prefix=before.replace("=3", "=2"))
        with self.assertRaisesRegex(Rejected, "unexpected_root_content"):
            article(suffix=after.replace("PD-old", "PD-old|1"))

    def test_separately_numbered_poem_has_one_complete_section_and_one_rule(self):
        before = RU_HEADER.replace("{{И!}}ван", "{{Ф!}}ёдор").replace("Сказка{{ЕДО|.|}}", "XI. Silentium!")
        after = "{{КатегорииСтатей|Автора|ВИД=поэзия|СОРТИРОВКА=Silentium!}}"
        scan = ('__NOEDITSECTION__\n==== <center><big>{{ВАР2|XI.|XI}}</big><br />'
                '{{razr|SILENTIUM!}}</center> ====\n{{^|1em}}\n{{bc/s}}\n'
                '<section begin=p161 /><poem>{{ВАР2|{{indent-em|1.2}}Стихъ\nДва'
                '|{{indent-em|1.2}}Стих\nДва}}</poem><section end=p161 />\n{{bc/e}}\n{{^|0.6em}}\n'
                '<div style="text-align: center;">[[Файл:Разделитель 01.svg|50px]]</div>')
        html = ('@1@<div><h4><center><big>XI.</big><br/>SILENTIUM!</center></h4></div>'
                '<div class="poem"><p><span style="margin-left:1.2em">&#8206;</span>Стихъ<br/>Два</p></div>'
                '<a class="mw-file-description" href="/wiki/Файл:Разделитель_01.svg">'
                '<img class="mw-file-element" width="50" height="6" '
                'src="//thumb.wikimedia.org/Разделитель_01.svg/60px-Разделитель_01.svg.png"/></a>')

        def poem(text=scan, rendered=html, suffix=after):
            return fixture("ru", [text], rendered, before=before, after=suffix, title="Том/ДО/Том III/XI. Silentium!")

        self.assertEqual(poem(), "XI.\nSILENTIUM!\n\nСтихъ\nДва\n")
        for changed in (scan.replace("end=p161", "end=p162"), scan.replace("Разделитель", "Другое"),
                        scan.replace("|XI}}", "|IX}}"), scan.replace("1.2", "1.5"),
                        scan.replace("{{indent-em|1.2}}Стих\n", "{{Ссылка}}Стих\n")):
            with self.subTest(changed=changed), self.assertRaises(Rejected):
                poem(text=changed)
        for changed in (html.replace("Разделитель", "Другое"), html.replace("&#8206;", "Примечание"),
                        html.replace('height="6"', 'height="16"'), html.replace("</a>", "Сосед</a>"),
                        html.replace("60px-Разделитель", "60px-Портрет")):
            with self.subTest(changed=changed), self.assertRaises(Rejected):
                poem(rendered=changed)
        with self.assertRaisesRegex(Rejected, "invalid_sort_title"):
            poem(suffix=after.replace("Silentium!", "Aliud!"))

    def test_spelling_templates_are_scoped_to_header_fields(self):
        header = RU_HEADER.replace("Сказка{{ЕДО|.|}}", "Смотр{{ЕДО|ъ.|}} Перв{{ЕДО|а|о}}го")
        self.assertEqual(fixture("ru", ["{{ВАР|Онъ|Он}}"], "@1@Онъ", before=header), "Онъ\n")
        for form in ("{{ЕДО|а|о}}", "{{и!}}", "{{ъ}}", "{{е}}", "{{и}}", "{{bc|Онъ}}", "{{^}}"):
            with self.subTest(form=form), self.assertRaises(Rejected):
                fixture("ru", ["{{ВАР|Онъ" + form + "|Он}}"], "@1@Онъ")

    def test_var_keeps_exactly_one_diplomatic_reading(self):
        for name in ("ВАР", "вар", "ВАР2"):
            with self.subTest(name=name):
                raw = "{{" + name + "|Вѣтръ|Ветер}}"
                self.assertEqual(fixture("ru", [raw], "@1@<p>Вѣтръ</p>"), "Вѣтръ\n")
                for wrong in ("Ветер", "ВѣтръВетер", "Вѣтръ <i>От редактора</i>"):
                    with self.assertRaisesRegex(Rejected, "render_transcription_mismatch"):
                        fixture("ru", [raw], "@1@<p>" + wrong + "</p>")

    def test_chekhov_layout_and_caveat_binding(self):
        scan = ("{{ВАР|{{c|{{xl|'''ТОНКІЙ.'''}}}}\n{{---|3em|1em}}\n—{{fsp}}Онъ."
                "|{{c|{{xl|'''ТОНКИЙ.'''}}}}\n{{---|3em|1em}}\n—{{fsp}}Ещ{{ё}}.}}")
        html = '@1@<div><b>ТОНКІЙ.</b></div><hr class="hr-custom" /><p>—&#x2007;Онъ.</p>'
        expected = "ТОНКІЙ.\n\n— Онъ.\n"
        approval = {"root": {"pageid": 1, "revid": 11}, "sha256": sha256(expected.encode()),
                    "items": [{"pageid": 3, "revid": 13, "reason": "proofread_level_3"}]}
        self.assertEqual(fixture("ru", [scan], html, quality=3, approved=approval), expected)
        with self.assertRaisesRegex(Rejected, "unapproved_caveat"):
            fixture("ru", [scan], html, quality=3)
        with self.assertRaisesRegex(Rejected, "render_separator_mismatch"):
            fixture("ru", [scan], html.replace('<hr class="hr-custom" />', ""))

    def test_verse_lines_stanzas_and_printed_signature(self):
        before = RU_HEADER + "<div class='text'>\n{{bc|"
        after = "}}\n</div>\n{{КатегорииСтатей|Автора|Переводчика|ТИП=журнал|ВИД=поэзия}}\n[[Категория:Поэзия]]"
        verse = ("__NOEDITSECTION__\n=== {{razr2|ПИРЪ}} ===\n{{^}}\n{{bc/s}}\n"
                 "<poem>{{indent|1.6|Разъ}}\nДва</poem>")
        last = "<br />\n<poem>{{indent|2|Три}}\nЧетыре</poem>\n{{br|<small>{{razr|{{sc|Имя.}}}}</small>}}"
        scans = ["{{ВАР2|" + verse + "|" + verse.replace("ъ", "") + "}}",
                 "{{ВАР2|" + last + "|" + last + "}}\n{{bc/e}}"]
        html = ('@1@<div><h3>ПИРЪ</h3></div><div class="poem"><p>Разъ<br/>\nДва</p></div>'
                '@2@<br/><div class="poem"><p>Три<br/>\nЧетыре</p></div><div><small>Имя.</small></div>')
        self.assertEqual(fixture("ru", scans, html, before=before, after=after),
                         "ПИРЪ\n\nРазъ\nДва\n\nТри\nЧетыре\n\nИмя.\n")
        with self.assertRaisesRegex(Rejected, "render_transcription_mismatch"):
            fixture("ru", scans, html.replace("Три<br/>", "Три "), before=before, after=after)
        with self.assertRaisesRegex(Rejected, "invalid_poem_layout"):
            fixture("ru", scans[:-1] + [scans[1].removesuffix("{{bc/e}}")], html)

    def test_page_split_pair_never_introduces_a_space_or_hyphen(self):
        left = "{{ВАР|На {{перенос|сто\u00ad|лѣ}}|На {{перенос|сто|ле}}}}"
        right = "{{ВАР|{{перенос2|сто\u00ad|лѣ}}, тутъ.|{{перенос2|сто|ле}}, тут.}}"
        html = "<p>@1@На @2@столѣ, тутъ.</p>"
        self.assertEqual(fixture("ru", [left, right], html), "На столѣ, тутъ.\n")
        for first, second in ((left, right.replace("лѣ", "лъ")), (left, right.replace("ле", "ли")),
                              (left.replace("\u00ad", "-"), right.replace("\u00ad", "-")),
                              (left, right.replace("перенос2", "перенос")),
                              (left + "слово", right), (left, right.replace(", тутъ", "буква"))):
            with self.subTest(second=second), self.assertRaises(Rejected):
                fixture("ru", [first, second], html)

    def test_untrusted_variants_including_unused_branch(self):
        for bad in ("{{ВАР|Разъ}}", "{{ВАР|Разъ|Раз|Ещё}}", "{{ВАР||Раз}}", "{{ВАР|Разъ| }}",
                    "{{ВАР|Разъ|{{X|Раз}}}}", "{{ВАР|Разъ|<ref>Опасно</ref>Раз}}",
                    "{{ВАР|Разъ|{{ё|x}}}}", "{{ВАР|Разъ|{{indent|1.6|}}}}",
                    "{{ВАР|{{c|{{fsp}}Разъ}}|Раз}}", "{{ВАР|Разъ{{fsp|2}}|Раз}}",
                    "{{ВАР|{{---|5em}}Разъ|Раз}}", "{{ВАР|{{indent|bad|Разъ}}|Раз}}",
                    "{{ВАР|{{razr|Разъ|лишнее}}|Раз}}", "{{ВАР|{{br|Разъ}}|Раз}}",
                    "{{ВАР|Разъ|{{xl|текст|2}}}}", "{{ВАР|Разъ|{{razr2|x=y}}}}",
                    "{{ВАР|Разъ|{{sc|}}}}", "{{ВАР|Разъ|{{bc/s|x}}}}", "{{ВАР|Разъ|{{bc/e|x}}}}",
                    "{{ВАР|Разъ|{{ВАР|Раз|Раз}}}}", "{{ВАР|Разъ|Раз}} Сосед", "{{ВАР|1=Разъ|2=Раз}}"):
            with self.subTest(bad=bad), self.assertRaises(Rejected):
                fixture("ru", [bad], "@1@<p>Разъ</p>")

    def test_unknown_header_navigation_and_out_of_scope_text(self):
        for bad in ("{{ъ|x}}", "{{ЕДО|x|y}}", "{{Другой}}", "{{и|{{ъ}}}}", "[[Сосед]]|Лишнее=1"):
            with self.subTest(bad=bad), self.assertRaises(Rejected):
                fixture("ru", ["{{ВАР|Я|Я}}"], "@1@Я", before=RU_HEADER.replace("{{ъ}}", bad))
        for after in ("{{bc|Текст}}", "{{КатегорииСтатей|А|ВИД=другое}}", "Сосед",
                      '<pages index="Сказка" from=2 to=2 />', "{{примечания}}"):
            with self.subTest(after=after), self.assertRaisesRegex(Rejected, "unexpected_root_content"):
                fixture("ru", ["{{ВАР|Я|Я}}"], "@1@Я", after=after)
        with self.assertRaisesRegex(Rejected, "not_diplomatic_edition"):
            fixture("ru", ["{{ВАР|Я|Я}}"], "@1@Я", title="Сказка (ВТ)")

    def test_must_have_exact_render_markers_and_scope(self):
        for html, reason in ((None, "missing_render"), ("Я", "render_page_order"),
                             ("@1@@1@Я", "render_page_order"), ("@1@<script>Я</script>", "unexpected_render"),
                             ('@1@<span style="display:none">Я</span>', "unexpected_hidden"),
                             ('@1@<div class="prp-pages-output">Я</div>', "duplicate_render_scope")):
            with self.subTest(html=html), self.assertRaisesRegex(Rejected, reason):
                fixture("ru", ["{{ВАР|Я|Я}}"], html)
        for change in ({"wikitext": "Другая"}, {"revid": 83}):
            with self.assertRaisesRegex(Rejected, "render_revision_mismatch"):
                fixture("ru", ["{{ВАР|Я|Я}}"], "@1@Я", changed_render=change)
