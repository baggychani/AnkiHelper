"""Examples checked against Anki 26.11 in disposable collections."""

from __future__ import annotations

import unittest

from anki_helper.anki_package import Field, NoteType, Template, cloze_ordinals, render_template
from anki_helper.card_generation import CardRules, cloze_numbers, compile_rules


def _rules(*fronts: str, fields: tuple[str, ...] = ("A", "B", "C"), cloze: bool = False) -> CardRules:
    return compile_rules(
        NoteType(
            id="1",
            name="Synthetic",
            fields=[Field(name, i) for i, name in enumerate(fields)],
            templates=[Template(str(i), front, "{{C}}") for i, front in enumerate(fronts)],
            css="",
            notes=[],
            is_cloze=cloze,
        )
    )


class StandardCardRulesTests(unittest.TestCase):
    def test_optional_reverse_requires_both_the_switch_and_the_answer(self) -> None:
        rules = _rules("{{A}}", "{{#C}}{{B}}{{/C}}")
        self.assertEqual(rules.requirements(), [[0, "any", [0]], [1, "all", [1, 2]]])
        self.assertEqual(rules.ordinals(["front", "back", ""]), [0])
        self.assertEqual(rules.ordinals(["front", "", "yes"]), [0])
        self.assertEqual(rules.ordinals(["front", "back", "yes"]), [0, 1])
        self.assertEqual(rules.ordinals(["", "back", "yes"]), [1])
        self.assertEqual(rules.ordinals(["", "", ""]), [])

    def test_only_the_question_and_visible_field_replacements_contribute(self) -> None:
        rules = _rules(
            '<img src="logo.png">',
            "{{#A}}static text{{/A}}",
            "{{B}}<!--\n{{A}}\n-->",
            "{{A}}",
        )
        self.assertEqual(rules.ordinals(["x", "", "on the back"]), [3])
        self.assertEqual(rules.ordinals(["", "", "on the back"]), [])
        self.assertEqual(rules.requirements()[:3], [[0, "none", []], [1, "none", []], [2, "any", [1]]])

    def test_editor_padding_is_empty_but_other_html_and_media_are_content(self) -> None:
        rules = _rules("{{A}}", "{{#A}}{{B}}{{/A}}")
        for value in ("", " \t\r\n", "<br>", "<BR />", "<Div><br/></dIV>", " <div> </div> \n<br>"):
            with self.subTest(empty=value):
                self.assertEqual(rules.ordinals([value, "x"]), [])
        for value in ("\u00a0", "&nbsp;", "<p></p>", "<b> </b>", "<img src=x>", "[sound:hello.mp3]"):
            with self.subTest(present=value):
                self.assertEqual(rules.ordinals([value, "x"]), [0, 1])

    def test_nested_conditions_and_negation_preserve_the_outer_scope(self) -> None:
        rules = _rules(
            "{{#A}}{{^B}}{{C}}{{/B}}{{/A}}",
            "{{#A}}{{#B}}{{C}}{{/B}}{{B}}{{/A}}",
            "{{^B}}{{B}}{{/B}}",
        )
        self.assertEqual(rules.ordinals(["a", "", "c"]), [0])
        self.assertEqual(rules.ordinals(["a", "b", "c"]), [1])
        self.assertEqual(rules.ordinals(["a", "b", ""]), [1])
        self.assertEqual(rules.ordinals(["", "b", "c"]), [])
        self.assertEqual(rules.requirements(), [[0, "all", [0, 2]], [1, "all", [0, 1]], [2, "any", [1]]])

    def test_legacy_requirements_cannot_express_every_condition(self) -> None:
        rules = _rules(
            "{{#A}}{{B}}{{C}}{{/A}}",
            "{{#A}}{{B}}{{/A}}{{C}}",
            "{{#A}}{{B}}{{C}}{{/A}}{{#B}}{{C}}{{/B}}",
        )
        self.assertEqual(rules.requirements(), [[0, "all", [0]], [1, "any", [2]], [2, "none", []]])
        self.assertEqual(rules.ordinals(["a", "", ""]), [])
        self.assertEqual(rules.ordinals(["a", "b", ""]), [0, 1, 2])
        self.assertEqual(rules.ordinals(["", "b", "c"]), [1, 2])

    def test_filters_and_old_delimiters_resolve_the_underlying_field(self) -> None:
        rules = _rules(
            "{{ text:A }}{{type:B}}",
            "{{# A }}{{tts en_US:text:B}}{{/ A }}",
            "{{=<% %>=}}<%#A%><%hint:B%><%/A%>{{C}}",
            "{{{A}}}",
        )
        self.assertEqual(rules.ordinals(["a", "", "c"]), [0, 3])
        self.assertEqual(rules.ordinals(["", "b", "c"]), [0])
        self.assertEqual(rules.ordinals(["a", "b", ""]), [0, 1, 2, 3])

    def test_special_fields_and_tag_presence(self) -> None:
        rules = _rules(
            "{{Deck}}",
            "{{Subdeck}}",
            "{{Type}}",
            "{{Card}}",
            "{{CardID}}",
            "{{CardFlag}}",
            "{{FrontSide}}",
            "{{Tags}}",
            "{{#Tags}}{{A}}{{/Tags}}",
            "{{^Tags}}{{B}}{{/Tags}}",
            "{{#c1}}{{A}}{{/c1}}",
        )
        self.assertEqual(rules.ordinals(["a", "b"], "  "), [0, 1, 2, 3, 4, 5, 9])
        self.assertEqual(rules.ordinals(["a", "b"], " tag "), [0, 1, 2, 3, 4, 5, 7, 8])
        self.assertEqual(rules.requirements()[7:10], [[7, "none", []], [8, "none", []], [9, "any", [1]]])

    def test_explicit_fields_override_special_fields(self) -> None:
        rules = _rules("{{Tags}}", "{{Deck}}", fields=("Tags", "Deck"))
        self.assertEqual(rules.ordinals(["", ""], "tag"), [])
        self.assertEqual(rules.ordinals(["a", "b"]), [0, 1])
        self.assertEqual(rules.requirements(), [[0, "any", [0]], [1, "any", [1]]])

    def test_malformed_section_does_not_affect_the_other_fronts(self) -> None:
        rules = _rules("{{#A}}{{B}}", "{{A}}{{/B}}", "{{B}}")
        self.assertEqual(rules.ordinals(["a", "b"]), [2])


class ClozeCardRulesTests(unittest.TestCase):
    def test_nested_shared_numbers_hints_and_other_fields(self) -> None:
        rules = _rules("{{cloze:A}}", cloze=True)
        values = ["{{c3,1::outer\n{{c2::inner::hint}}::hint}} {{c3::again}}", "{{c7::extra}}"]
        self.assertEqual(cloze_numbers(values), [1, 2, 3, 7])
        self.assertEqual(rules.ordinals(values), [0, 1, 2, 6])
        self.assertEqual(rules.requirements(), [[0, "any", [0]]])
        self.assertEqual(rules.ordinals(["ordinary text"]), [])
        self.assertEqual(_rules("{{cloze:A}}").ordinals(values), [0])

    def test_missing_closures_do_not_count_inner_numbers_or_cross_fields(self) -> None:
        values = ["{{c1::ok}} {{c2::unfinished {{c3::inner}}", "}} {{c4::}}", "{{c5::broken}"]
        self.assertEqual(cloze_numbers(values), [1, 4])

    def test_number_syntax_range_and_ordinal_limit(self) -> None:
        values = [
            "{{c0::zero}} {{C4::capital}} {{c-6::negative}} {{c1, 3::spaces}} {{c2x::bad}}",
            "{{c0007,,8,::ok}} {{c499::ok}} {{c500::ok}} {{c501::ok}} {{c65535::ok}} {{c65536::overflow}}",
            "{{c" + "9" * 5000 + "::overflow}}",
        ]
        self.assertEqual(cloze_numbers(values), [7, 8, 499, 500, 501, 65535])
        self.assertEqual(_rules("{{cloze:A}}", cloze=True).ordinals(values), [6, 7, 498, 499, 499, 499])

    def test_nesting_depth_limit(self) -> None:
        nested = "".join("{{c" + str(i) + "::" for i in range(1, 13)) + "word" + "}}" * 12
        self.assertEqual(cloze_numbers([nested]), list(range(1, 11)))


class ClozePreviewTests(unittest.TestCase):
    fields = [Field("A", 0), Field("B", 1)]
    template = Template("Preview", "{{cloze:A}}", "{{cloze:A}}")

    def test_nested_questions_hide_only_the_requested_deletion(self) -> None:
        values = ["{{c1::start {{c2::middle::inner}} end::outer}}", ""]
        self.assertEqual(cloze_ordinals(self.template, self.fields, values), [1, 2])
        self.assertEqual(
            render_template(self.template.front, self.fields, values),
            '<span class="cloze" data-ordinal="1">[outer]</span>',
        )
        self.assertEqual(
            render_template(self.template.front, self.fields, values, cloze_ordinal=2),
            '<span class="cloze-inactive" data-ordinal="1">start '
            '<span class="cloze" data-ordinal="2">[inner]</span> end</span>',
        )
        self.assertEqual(
            render_template(self.template.back, self.fields, values, is_answer=True),
            '<span class="cloze" data-ordinal="1">start '
            '<span class="cloze-inactive" data-ordinal="2">middle</span> end</span>',
        )

    def test_shared_numbers_and_hints(self) -> None:
        values = ["{{c3,1,3::answer::a::b}} {{c1::second::}}", "{{c4::extra}}"]
        self.assertEqual(cloze_ordinals(self.template, self.fields, values), [1, 3])
        self.assertEqual(
            render_template(self.template.front, self.fields, values),
            '<span class="cloze" data-ordinal="1,3">[a::b]</span> <span class="cloze" data-ordinal="1">[]</span>',
        )
        self.assertEqual(
            render_template(self.template.front, self.fields, values, cloze_ordinal=3),
            '<span class="cloze" data-ordinal="1,3">[a::b]</span> '
            '<span class="cloze-inactive" data-ordinal="1">second</span>',
        )

    def test_incomplete_group_does_not_leak_answers_or_offer_extra_cards(self) -> None:
        values = ["{{c1::ok}} before {{c2::unfinished {{c3::secret}}", ""]
        self.assertEqual(cloze_ordinals(self.template, self.fields, values), [1])
        self.assertEqual(
            render_template(self.template.front, self.fields, values),
            '<span class="cloze" data-ordinal="1">[...]</span> before ',
        )
        self.assertEqual(render_template(self.template.front, self.fields, values, cloze_ordinal=3), "")
        self.assertEqual(render_template(self.template.front, self.fields, ["{{c1::unfinished"]), "")

    def test_unrelated_cloze_filtered_field_is_blank(self) -> None:
        values = ["{{c1::one}}", "{{c2::two}}"]
        self.assertEqual(
            render_template("{{cloze:A}}|{{cloze:B}}", self.fields, values, cloze_ordinal=2),
            '|<span class="cloze" data-ordinal="2">[...]</span>',
        )
