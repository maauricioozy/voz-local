"""Dicionário: persistência, migração, pista, correções conservadoras, importação e sugestões."""

import json
import tempfile
import unittest
from pathlib import Path
from voz_local.dictionary import (
    Dictionary,
    DictionaryError,
    LIMIT,
    estimate_tokens,
    is_protected,
    levenshtein1,
    parse_import,
)


class DictionaryBase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.d = Dictionary(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def fix(self, text, **kw):
        return self.d.correct(text, **kw)[0]


class PersistenceTests(DictionaryBase):
    def test_persists_after_reopen(self):
        t = self.d.add('Bruna Martinelli', ['Bruna Martineli'], favorite=True)
        again = Dictionary(self.root).get(t.id)
        self.assertEqual(
            (again.term, again.variants, again.favorite, again.origin),
            ('Bruna Martinelli', ['Bruna Martineli'], True, 'manual'),
        )
        self.assertTrue(again.created)

    def test_migration_keeps_every_old_term_once(self):
        old = ['Otávio', 'PixelDoc', 'pixeldoc', 'Google Ads', 'Termo pessoal']
        self.assertEqual(self.d.migrate_from_settings(old), 4)
        self.assertEqual(
            sorted(t.term for t in self.d.terms), ['Google Ads', 'Otávio', 'PixelDoc', 'Termo pessoal']
        )
        self.assertTrue(all(t.origin == 'importado' for t in self.d.terms))
        # Segunda abertura não repete nem ressuscita termos excluídos.
        self.d.delete(self.d.find('Termo pessoal').id)
        again = Dictionary(self.root)
        self.assertEqual(again.migrate_from_settings(old), 0)
        self.assertIsNone(again.find('Termo pessoal'))

    def test_corrupt_file_is_preserved(self):
        (self.root / 'dicionario.json').write_text('{quebrado', encoding='utf-8')
        d = Dictionary(self.root)
        self.assertTrue(d.load_error)
        with self.assertRaises(DictionaryError):
            d.add('Gemini')
        self.assertEqual((self.root / 'dicionario.json').read_text(encoding='utf-8'), '{quebrado')

    def test_atomic_utf8_file(self):
        self.d.add('Zoé Figueira', ['Zoé Figeira'])
        data = json.loads((self.root / 'dicionario.json').read_text(encoding='utf-8'))
        self.assertEqual(data['terms'][0]['variants'], ['Zoé Figeira'])
        self.assertFalse(list(self.root.glob('*.tmp')))

    def test_crud_favorite_and_sort(self):
        a = self.d.add('Kiwilab')
        b = self.d.add('Cloudflare')
        c = self.d.add('handoff')
        self.d.toggle_favorite(c.id)
        b.uses = 9
        self.assertEqual([t.term for t in self.d.listing(sort='az')], ['Cloudflare', 'handoff', 'Kiwilab'])
        self.assertEqual(self.d.listing(sort='used')[0].term, 'Cloudflare')
        self.assertEqual(self.d.listing(sort='favorites')[0].term, 'handoff')
        self.assertEqual([t.term for t in self.d.listing('cloud')], ['Cloudflare'])
        self.d.update(a.id, 'Kiwilab', ['kiwi lab'])
        self.assertEqual(self.d.listing('wilab')[0].term, 'Kiwilab')
        self.d.delete(a.id)
        self.assertIsNone(self.d.find('Kiwilab'))

    def test_duplicates_and_conflicts_rejected(self):
        self.d.add('Gemini', ['jeminai'])
        for term, variants in [
            ('gemini', []),
            ('Jeminai', []),
            ('Outro', ['Jeminai']),
            ('Outro', ['Gemini']),
        ]:
            with self.assertRaises(DictionaryError):
                self.d.add(term, variants)

    def test_protected_variants_rejected(self):
        for variant in ['não', 'meta', 'R$ 1.500,00', '1500', 'para']:
            with self.assertRaises(DictionaryError, msg=variant):
                self.d.add('Termo', [variant])
        self.assertTrue(is_protected('nunca'))
        self.assertFalse(is_protected('cloud flare'))

    def test_limit(self):
        from voz_local.dictionary import Term

        self.d.terms = [Term(term=f'Termo{n}') for n in range(LIMIT)]
        with self.assertRaises(DictionaryError):
            self.d.add('Excedente')
        plan = (
            self.d.plan_import(self.root / 'extra.txt')
            if (self.root / 'extra.txt').write_text('Novo', encoding='utf-8')
            else None
        )
        self.assertEqual(plan.new, [])
        self.assertTrue(any('limite' in e for e in plan.errors))


class HintTests(DictionaryBase):
    def test_favorites_then_most_used_within_budget(self):
        a = self.d.add('Alfa')
        b = self.d.add('Bravo')
        self.d.add('Charlie', favorite=True)
        b.uses = 10
        a.uses = 2
        self.assertEqual(self.d.hint_terms(), ['Charlie', 'Bravo', 'Alfa'])
        # Orçamento curto: o favorito entra, o resto não.
        self.assertEqual(
            self.d.hint_terms(budget_tokens=4, count_tokens=lambda s: len(s.split(',')) * 3), ['Charlie']
        )

    def test_budget_respected_with_many_terms(self):
        from voz_local.dictionary import Term

        self.d.terms = [Term(term=f'Nome Composto Número {n}') for n in range(300)]
        hint = self.d.hint()
        self.assertLessEqual(estimate_tokens(hint), 200)
        self.assertTrue(hint)


class CorrectionTests(DictionaryBase):
    def setUp(self):
        super().setUp()
        self.d.add('Zoé Figueira')
        self.d.add('Cloudflare')
        self.d.add('Bruna Martinelli', ['Bruna Martineli'])
        self.d.add('Gemini', ['Jeminai'])
        self.d.add('handoff', ['rand off'])
        self.d.add('Google Ads')
        self.d.add('WhatsApp')
        self.d.add('Meta')
        self.d.add('Otávio')
        self.d.add('Contako')

    def test_01_alt_spelling_only_when_registered(self):
        self.assertEqual(self.fix('Falei com o Zoé Figeira hoje.'), 'Falei com o Zoé Figeira hoje.')
        self.d.update(self.d.find('Zoé Figueira').id, 'Zoé Figueira', ['Zoé Figeira'])
        self.assertEqual(self.fix('Falei com o Zoé Figeira hoje.'), 'Falei com o Zoé Figueira hoje.')

    def test_02_alt_spelling_case_and_accent_insensitive(self):
        self.d.update(self.d.find('Zoé Figueira').id, 'Zoé Figueira', ['Zoé Figeira'])
        self.assertEqual(self.fix('zoe figeira confirmou'), 'Zoé Figueira confirmou')

    def test_03_explicit_variant_joins_words(self):
        self.d.update(self.d.find('Cloudflare').id, 'Cloudflare', ['cloud flare'])
        self.assertEqual(self.fix('O DNS está na cloud flare.'), 'O DNS está na Cloudflare.')

    def test_04_join_and_split_compound_terms(self):
        self.assertEqual(self.fix('Manda no Whats App.'), 'Manda no WhatsApp.')
        self.assertEqual(self.fix('Abra o googleads agora.'), 'Abra o Google Ads agora.')

    def test_05_no_join_across_punctuation(self):
        self.assertEqual(self.fix('Era o whats. App novo.'), 'Era o whats. App novo.')

    def test_06_negation_and_value_preserved(self):
        text = 'Não autorizei R$ 1.500,00 para a Cloudflare.'
        self.assertEqual(self.fix(text), text)

    def test_07_numbers_and_phone_preserved(self):
        text = 'Ligue 0800 123 4567 até 15h30, são 3 mil.'
        self.assertEqual(self.fix(text, fuzzy=True), text)

    def test_08_proper_name_capitalized(self):
        self.assertEqual(self.fix('fala com o otavio sobre o gemini'), 'fala com o Otávio sobre o Gemini')

    def test_09_common_word_term_not_touched(self):
        self.assertEqual(self.fix('A meta do mês é vender mais.'), 'A meta do mês é vender mais.')

    def test_10_lowercase_term_keeps_sentence_capital(self):
        self.assertEqual(
            self.fix('Handoff pronto. O handoff ficou bom.'), 'Handoff pronto. O handoff ficou bom.'
        )
        self.assertEqual(self.fix('Fiz o rand off ontem.'), 'Fiz o handoff ontem.')

    def test_11_whole_words_only(self):
        self.assertEqual(self.fix('Os Geminianos e o Contakos.'), 'Os Geminianos e o Contakos.')

    def test_12_fuzzy_off_by_default(self):
        self.assertEqual(self.fix('O servidor Contaku caiu.'), 'O servidor Contaku caiu.')
        self.assertEqual(self.fix('O servidor Contaku caiu.', fuzzy=True), 'O servidor Contako caiu.')

    def test_13_fuzzy_never_changes_common_words(self):
        text = 'Mande o contato, a cadeira e a proposta, não a tabela.'
        self.assertEqual(self.fix(text, fuzzy=True), text)

    def test_14_fuzzy_ignores_short_words(self):
        self.d.add('Zendar')
        self.assertEqual(self.fix('Zentar chegou.', fuzzy=True), 'Zendar chegou.')
        self.assertEqual(
            self.fix('O Zenda chegou e o Gemin também.', fuzzy=True), 'O Zenda chegou e o Gemin também.'
        )

    def test_15_single_pass_no_cascade(self):
        self.d.add('Alfa', ['Beta Nome'])
        self.d.add('Beta Nome Composto')
        self.assertEqual(self.fix('Beta Nome Composto e Beta Nome.'), 'Beta Nome Composto e Alfa.')

    def test_16_common_words_never_changed(self):
        text = 'Eu não sei se a reunião de quinta foi boa, mas o cliente gostou do plano.'
        self.assertEqual(self.fix(text, fuzzy=True), text)

    def test_17_registered_name_variant(self):
        self.assertEqual(
            self.fix('O Bruna Martineli falou de Jeminai.'), 'O Bruna Martinelli falou de Gemini.'
        )

    def test_18_uses_counted_only_on_final(self):
        g = self.d.find('Gemini')
        self.fix('Gemini e gemini', count=False)
        self.assertEqual(g.uses, 0)
        self.fix('Gemini e gemini')
        self.assertEqual(Dictionary(self.root).find('Gemini').uses, 2)

    def test_19_independent_of_cleanup_and_changes_listed(self):
        text, changes = self.d.correct('o jeminai')
        self.assertEqual(text, 'o Gemini')
        self.assertEqual(changes, [('jeminai', 'Gemini')])

    def test_20_line_breaks_preserved(self):
        self.assertEqual(self.fix('Whats\nApp e gemini'), 'Whats\nApp e Gemini')

    def test_levenshtein(self):
        self.assertTrue(levenshtein1('contaku', 'contako'))
        self.assertTrue(levenshtein1('zentar', 'zendar'))
        self.assertTrue(levenshtein1('gemin', 'gemini'))
        self.assertFalse(levenshtein1('abc', 'abc'))
        self.assertFalse(levenshtein1('contato', 'contrato1'))


class PalavraComumComAcentoTests(DictionaryBase):
    """Palavra frequente com acento tem a mesma proteção da palavra sem acento."""

    def test_correcao_por_semelhanca_nao_troca_palavra_acentuada(self):
        self.d.add('Reunyao')
        self.assertEqual(self.d.correct('A reunião começou.', fuzzy=True)[0], 'A reunião começou.')

    def test_palavra_acentuada_nao_vira_grafia_alternativa(self):
        for palavra in ('reunião', 'você', 'também', 'três', 'até'):
            with self.subTest(palavra=palavra):
                self.assertTrue(is_protected(palavra))
                with self.assertRaises(DictionaryError):
                    self.d.add('Termo ' + palavra, [palavra])


class ImportTests(DictionaryBase):
    def write(self, name, text, encoding='utf-8'):
        p = self.root / name
        p.write_text(text, encoding=encoding)
        return p

    def test_txt_preview_and_apply(self):
        p = self.write('termos.txt', '# comentário\nGemini\n\nKiwilab\nGemini\n')
        plan = self.d.plan_import(p)
        self.assertEqual([t.term for t in plan.new], ['Gemini', 'Kiwilab'])
        self.assertEqual(plan.duplicates, ['Gemini'])
        self.assertEqual(len(self.d.terms), 0)  # prévia não grava
        self.assertEqual(self.d.apply_import(plan), 2)
        self.assertEqual(Dictionary(self.root).find('Kiwilab').origin, 'importado')

    def test_reimport_keeps_favorite_without_duplicate(self):
        g = self.d.add('Gemini', favorite=True)
        g.uses = 7
        self.d.save()
        plan = self.d.plan_import(self.write('de-novo.txt', 'Gemini\ngemini\n'))
        self.assertEqual(plan.new, [])
        self.d.apply_import(plan)
        again = Dictionary(self.root)
        self.assertEqual(len(again.terms), 1)
        self.assertTrue(again.find('Gemini').favorite)
        self.assertEqual(again.find('Gemini').uses, 7)

    def test_csv_with_variants_and_merge(self):
        self.d.add('Cloudflare', favorite=True)
        p = self.write(
            'termos.csv',
            'termo,grafias_erradas\nCloudflare,cloud flare;claud flare\nZoé Figueira,Zoé Figeira\n',
        )
        plan = self.d.plan_import(p)
        self.assertEqual([t.term for t in plan.new], ['Zoé Figueira'])
        self.assertEqual(plan.new[0].variants, ['Zoé Figeira'])
        self.assertEqual(plan.merge[0][1], ['cloud flare', 'claud flare'])
        self.d.apply_import(plan)
        c = self.d.find('Cloudflare')
        self.assertTrue(c.favorite)
        self.assertEqual(c.variants, ['cloud flare', 'claud flare'])

    def test_csv_semicolon_excel_and_cp1252(self):
        p = self.write(
            'excel.csv', 'Termo;Grafias erradas\nOtávio;"Otavio Fontis|Otavio Fontess"\n', encoding='cp1252'
        )
        rows, errors = parse_import(p)
        self.assertEqual(rows, [(2, 'Otávio', ['Otavio Fontis', 'Otavio Fontess'])])
        self.assertEqual(errors, [])

    def test_errors_are_clear(self):
        p = self.write('ruim.csv', 'termo,grafias_erradas\nTermo Bom,não\n,\n' + 'x' * 90 + ',\n')
        plan = self.d.plan_import(p)
        self.assertEqual([t.term for t in plan.new], ['Termo Bom'])
        self.assertTrue(any('palavra comum' in e for e in plan.errors))
        self.assertTrue(any('longo' in e for e in plan.errors))
        with self.assertRaises(DictionaryError):
            self.d.plan_import(self.write('termos.docx', 'x'))


class SuggestionTests(DictionaryBase):
    def test_new_name_suggested(self):
        s = self.d.suggestions('Falei com a marisol hoje.', 'Falei com a Marisol hoje.')
        self.assertEqual([(x.term, x.variant) for x in s], [('Marisol', '')])

    def test_replacement_becomes_variant_with_full_name(self):
        s = self.d.suggestions('Reunião com Zoé Figeira amanhã.', 'Reunião com Zoé Figueira amanhã.')
        self.assertEqual([(x.term, x.variant) for x in s], [('Zoé Figueira', 'Zoé Figeira')])

    def test_common_edits_and_known_terms_not_suggested(self):
        self.d.add('Gemini')
        self.assertEqual(self.d.suggestions('eu vou amanha no gemini', 'Eu não vou amanhã no Gemini.'), [])

    def test_negation_never_becomes_variant(self):
        s = self.d.suggestions('Não manda pro Bruno', 'Não manda pro Brunno Alves')
        self.assertTrue(all(x.variant != 'Não' for x in s))


if __name__ == '__main__':
    unittest.main()
