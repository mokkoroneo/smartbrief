import unittest

from cli import extract
from mediawiki import Rejected
from test_intake import pin, response


class FrenchExtractionTest(unittest.TestCase):
    def fr(self, scans, html, *, qualities=None, prefix="Livre exemple", changed_index=None,
           root_before="", checks=None):
        root = pin("Exemple", 1)
        index = pin(f"Livre:{prefix}", 2)
        pages = [pin(f"Page:Livre exemple/{i}", i + 2) for i in range(1, len(scans) + 1)]
        qualities = qualities if qualities is not None else [4] * len(scans)
        wikitext = root_before + f'<pages index="Livre_exemple" from="1" to="{len(scans)}" />'
        manifest = {"language": "fr", "root": root, "index": index, "pages": pages}
        for i, page in enumerate(pages, 1):
            html = html.replace(f"@{i}@", f'<span class="ws-pagenum" title="{page["title"]}"></span>')
        render = root | {"wikitext": wikitext, "text": f'<div class="prp-pages-output">{html}</div>'}
        return extract(manifest, [response(root, wikitext)],
                       [response(changed_index or index, "Table")],
                       [response(page, text, quality) for page, text, quality in zip(pages, scans, qualities)],
                       render, checks=checks)

    def test_headings_language_blocks_break_and_div_text(self):
        raw, evidence = self.fr(['<div style="margin:1em">{{T3|Titre<br />Suite}}</div>'
                                 '\n{{T4|Chapitre|fw=bold}}\n<div>Vers {{Lang|la|verba}}.</div>'],
                                '@1@<div><h3>Titre<br />Suite</h3></div><h4>Chapitre</h4>'
                                '<div>Vers <span lang="la">verba</span>.</div>')
        self.assertEqual(raw.decode(), "Titre\nSuite\n\nChapitre\n\nVers verba.\n")
        self.assertEqual(evidence["extractor_version"], "gate3-2a2")

    def test_poem_lines_stanzas_heading_separator_and_signature(self):
        raw, _ = self.fr(['{{c|Le<br>{{T|Poème|200}}|lh=3}}{{—|lh=3}}\n'
                          '<poem>Un\nDeux\n\nTrois</poem>',
                          '<poem>Quatre\nCinq</poem>\n{{d|Signature|5|sc}}'],
                         '@1@<div>Le<br />Poème</div><hr/><div class="poem">'
                         '<p>Un<br/>\nDeux<br/>\n<br/>\nTrois\n</p></div>@2@'
                         '<div class="poem"><p>Quatre<br/>\nCinq</p></div><div>Signature</div>',
                         root_before="{{TextQuality|100%}}\n")
        self.assertEqual(raw.decode(), "Le\nPoème\n\n—\n\nUn\nDeux\n\nTrois\nQuatre\nCinq\n\nSignature\n")
        with self.assertRaisesRegex(Rejected, "poem_line_mismatch"):
            self.fr(["<poem>Un\nDeux</poem>"], '@1@<div class="poem"><p>Un Deux</p></div>')

    def test_split_across_adjacent_pages_including_punctuation(self):
        checks = []
        raw, _ = self.fr(["''La {{tiret|par|ole}}''", "''{{tiret2|par|ole}}, ici.''"],
                         "<p>@1@La @2@parole, ici.</p>", checks=checks)
        self.assertEqual(raw.decode(), "La parole, ici.\n")
        self.assertEqual(checks, [{"kind": "split_word", "pages": ["Page:Livre exemple/1",
                                                                  "Page:Livre exemple/2"],
                                   "left": ["par", "ole"], "right": ["par", "ole"], "joined": "parole"}])

    def test_unmatched_mismatched_and_misplaced_split_words(self):
        for scans, reason in [(["La {{tiret|par|ole}}", "suite"], "split_boundary_mismatch"),
                              (["La {{tiret|par|ole}}", "{{tiret2|par|tie}}"], "split_boundary_mismatch"),
                              (["La {{tiret|par|ole}} suite", "{{tiret2|par|ole}}"], "split_boundary_mismatch"),
                              (["La", "{{tiret2|par|ole}}"], "unpaired_tiret2")]:
            checks = []
            with self.subTest(scans=scans), self.assertRaisesRegex(Rejected, reason):
                self.fr(scans, "<p>@1@La @2@parole</p>", checks=checks)
            self.assertIsNone(checks[-1]["joined"])

    def test_blank_level_zero_requires_both_sources(self):
        blank = '<noinclude><pagequality level="0" user="Test" /></noinclude><noinclude>Page 2</noinclude>'
        scans = ["Début.", blank, "Fin."]
        raw, evidence = self.fr(scans, "<p>@1@Début.</p><p>@3@Fin.</p>", qualities=[4, 0, 3])
        self.assertEqual(raw.decode(), "Début.\n\nFin.\n")
        self.assertFalse(evidence["checks"][0]["render_marker"])
        with self.assertRaisesRegex(Rejected, "render_page_order"):
            self.fr(scans, "<p>@1@Début.</p>@2@<p>@3@Fin.</p>", qualities=[4, 0, 3])
        for unconfirmed in [blank + "texte", "", "<nowiki />"]:
            with self.subTest(raw=unconfirmed), self.assertRaisesRegex(Rejected, "nonempty_or_unconfirmed"):
                self.fr(["Début.", unconfirmed], "<p>@1@Début.</p>", qualities=[4, 0])

    def test_corr_adopts_attested_printed_form(self):
        html = '<p>@1@Le <span class="coquille" title="chatt">chat</span> dort.</p>'
        raw, evidence = self.fr(["Le {{Corr|chatt|chat}} dort."], html)
        self.assertEqual(raw.decode(), "Le chatt dort.\n")
        self.assertEqual(evidence["checks"][0]["render_text"], "chat")
        with self.assertRaisesRegex(Rejected, "unresolved_corr_render"):
            self.fr(["Le {{Corr|chat|chatt}} dort."], html)

    def test_unknown_templates_and_adjacent_render_text_are_rejected(self):
        with self.assertRaisesRegex(Rejected, "unknown_template"):
            self.fr(["{{Lang|fr|{{Inconnu|texte}}}}"], "<p>@1@texte</p>")
        with self.assertRaisesRegex(Rejected, "unknown_root_template"):
            self.fr(["texte"], "<p>@1@texte</p>", root_before="{{Inconnu|texte}}")
        with self.assertRaisesRegex(Rejected, "render_transcription_mismatch"):
            self.fr(["texte"], "<p>@1@texte</p><div>Autre œuvre</div>")

    def test_index_normalization_preserves_identity(self):
        self.assertEqual(self.fr(["Texte."], "<p>@1@Texte.</p>",
                                 changed_index=pin("Livre:Livre_exemple", 2))[0], b"Texte.\n")
        with self.assertRaisesRegex(Rejected, "index_mismatch"):
            self.fr(["Texte."], "<p>@1@Texte.</p>", prefix="Autre livre")
        for wrong in [pin("Livre:Livre_exemple", 20), pin("Livre:Livre_exemple", 2) | {"revid": 30}]:
            with self.subTest(index=wrong), self.assertRaisesRegex(Rejected, "revision_mismatch"):
                self.fr(["Texte."], "<p>@1@Texte.</p>", changed_index=wrong)

    def test_first_page_rule_and_validation_status(self):
        text = "{{t2|Le titre}}\n{{séparateur|m=2em}}\nTexte."
        html = '@1@<h2>Le titre</h2><hr style="clear:both;margin:2em auto ;width:8em;" /><p>Texte.</p>'
        raw, _ = self.fr([text], html, root_before="{{TextQuality|Textes validés}}\n")
        self.assertEqual(raw.decode(), "Le titre\n\n—\n\nTexte.\n")
        with self.assertRaisesRegex(Rejected, "invalid_separator"):
            self.fr([text], html.replace("2em", "3em"))
        with self.assertRaisesRegex(Rejected, "unknown_template"):
            self.fr([text.replace("2em", "3em")], html)
        with self.assertRaisesRegex(Rejected, "unknown_root_template"):
            self.fr([text], html, root_before="{{TextQuality|Textes validés|autre}}")
        with self.assertRaisesRegex(Rejected, "unexpected_template_nesting"):
            self.fr([text], html, root_before="{{TextQuality|{{TextQuality|100%}}Textes validés}}")

    def test_drop_capital_and_royal_name_require_corresponding_render(self):
        text = "{{Lettrine|C}}{{sc|omme}} {{roi|Louis|XIII}}."
        html = ('@1@<p><span class="lettrine-lettre">C</span><span class="sc">omme</span> '
                'Louis&#160;<span title="13">XIII</span>.</p>')
        self.assertEqual(self.fr([text], html)[0].decode(), "Comme Louis\u00a0XIII.\n")
        for changed in (html.replace("lettrine-lettre", "autre"), html.replace('"13"', '"14"')):
            with self.subTest(changed=changed), self.assertRaises(Rejected):
                self.fr([text], changed)
        for bad in ("{{Lettrine|CC}}{{sc|omme}}", "{{Lettrine|{{sc|C}}}}{{sc|omme}}",
                    "{{roi|Louis|XIII|2}}", "{{roi|Louis|XIV}}", "{{sc|{{roi|Louis|XIII}}}}"):
            with self.subTest(bad=bad), self.assertRaises(Rejected):
                self.fr([bad], html)

    def test_sep4_is_only_a_verified_terminal_ornament(self):
        text = "Fin.\n\n{{sep4}}"
        html = ('@1@<p>Fin.</p><div class="skin-invert"><figure><span>'
                '<img class="mw-file-element" width="100" height="7" alt="Séparateur" '
                'src="//thumb.wikimedia.org/Sep4.svg/120px-Sep4.svg.png" /></span>'
                '<figcaption></figcaption></figure></div>')
        self.assertEqual(self.fr([text], html)[0], b"Fin.\n")
        for changed in (html.replace("Sep4", "Photo"), html.replace("</figcaption>", "Note</figcaption>"),
                        html.replace('width="100"', 'width="50"'), html + "<p>Après.</p>", "@1@<p>Fin.</p>"):
            with self.subTest(changed=changed), self.assertRaisesRegex(Rejected, "invalid_sep4"):
                self.fr([text], changed)
        with self.assertRaisesRegex(Rejected, "unknown_template"):
            self.fr([text.replace("sep4", "sep4|2")], html)
