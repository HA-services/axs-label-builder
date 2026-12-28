import base64
import io
from time import perf_counter
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, new_test_user, tagged
from odoo.tests.common import TransactionCase
from odoo.tools import mute_logger

from ..models.tools import get_param_bool, set_param

EAN = '5901234123457'


class LabelCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.Template = cls.env['axb.label.template']
        cls.roll = cls.env.ref('axs_label_builder.template_product_roll')
        cls.sheet = cls.env.ref('axs_label_builder.template_product_a4')
        cls.shelf = cls.env.ref('axs_label_builder.template_shelf_roll')
        cls.address = cls.env.ref('axs_label_builder.template_address_a4')
        cls.categ = cls.env['product.category'].create({'name': 'Coffee Beans'})
        cls.product = cls.env['product.product'].create({
            'name': 'Arabica Blend 1 kg', 'default_code': 'ARB-1000', 'barcode': EAN, 'list_price': 24.5,
            'categ_id': cls.categ.id,
        })
        cls.product2 = cls.env['product.product'].create({'name': 'Espresso Cups', 'list_price': 9.0})
        cls.currency = cls.env.company.currency_id
        cls.partner = cls.env['res.partner'].create({
            'name': 'Northwind Traders', 'street': '45 Market Street', 'city': 'Lisbon', 'zip': '1100-148',
            'country_id': cls.env.ref('base.pt').id,
        })

    def _template(self, elements, **vals):
        return self.Template.create(dict({
            'name': 'Test 50 x 30', 'paper': 'label', 'label_width': 50, 'label_height': 30, 'cols': 1, 'rows': 1,
            'margin_top': 0, 'margin_left': 0, 'gap_x': 0, 'gap_y': 0,
            'element_ids': [(0, 0, dict({'pos_x': 1, 'pos_y': 1, 'width': 40, 'height': 5}, **e)) for e in elements],
        }, **vals))

    def _texts(self, template, record, ctx=None):
        ctx = ctx or template._render_context(pricelist=self.env['product.pricelist'],
                                               promo_pricelist=self.env['product.pricelist'])
        return [str(el['html']) for el in template._render_label(record, ctx) if el['html'] is not None]

    def _percent_rule(self, percent):
        """A pricelist rule taking a percentage off the sales price (the field names differ by version)."""
        if 'percent_price' in self.env['product.pricelist.item']._fields:
            return {'compute_price': 'percentage', 'percent_price': percent}
        return {'compute_price': 'discount', 'price_discount': percent}

    def _money(self, amount, currency=None):
        from odoo.tools import format_amount
        return format_amount(self.env, amount, currency or self.currency)


@tagged('post_install', '-at_install', 'axs_label_builder')
class TestTemplates(LabelCase):

    def test_01_ready_made_templates_and_paper_formats(self):
        templates = self.Template.search([('id', 'in', [
            self.roll.id, self.sheet.id, self.shelf.id, self.address.id,
            self.env.ref('axs_label_builder.template_address_letter').id])])
        self.assertEqual(len(templates), 5)
        self.assertEqual(self.sheet.labels_per_page, 21)
        self.assertEqual(self.roll.labels_per_page, 1)
        self.assertEqual(self.sheet.paperformat_id.format, 'A4')
        self.assertEqual(self.env.ref('axs_label_builder.template_address_letter').paperformat_id.format, 'Letter')
        roll_format = self.roll.paperformat_id
        self.assertEqual((roll_format.format, roll_format.page_width, roll_format.page_height), ('custom', 57, 38))
        self.assertEqual((roll_format.margin_top, roll_format.margin_left, roll_format.dpi), (0, 0, 96))
        self.roll.write({'label_width': 60.2})
        self.assertEqual(roll_format.page_width, 61)

    def test_02_layout_positions_skip_and_pages(self):
        pages = self.sheet._layout([(self.product, 20), (self.product2, 5)], skip=2)
        self.assertEqual(len(pages), 2)
        self.assertEqual(len(pages[0]['labels']), 19)
        self.assertEqual(len(pages[1]['labels']), 6)
        first = pages[0]['labels'][0]['style']
        # skipped positions 1 and 2: the first label is in the third column of the first row
        self.assertIn('left: %.2fmm' % (7.2 + 2 * (63.5 + 2.5)), first)
        self.assertIn('top: 15.15mm', first)
        second_row = pages[0]['labels'][1]['style']
        self.assertIn('left: 7.20mm', second_row)
        self.assertIn('top: %.2fmm' % (15.15 + 38.1), second_row)
        self.assertIn('width: 210.00mm', pages[0]['style'])
        self.assertEqual(self.sheet._layout([(self.product, 0)]), [])

    def test_03_values_prefix_formats_and_placeholders(self):
        template = self._template([
            {'kind': 'field', 'field_path': 'name'},
            {'kind': 'field', 'field_path': 'default_code', 'prefix': 'Ref. '},
            {'kind': 'field', 'field_path': 'categ_id'},
            {'kind': 'text', 'text': 'Code {{ default_code }} in {{ categ_id.name }}'},
            {'kind': 'field', 'field_path': 'description_sale', 'prefix': 'Note: '},
            {'kind': 'field', 'field_path': 'sale_ok'},
            {'kind': 'field', 'field_path': 'type'},
        ])
        texts = self._texts(template, self.product)
        self.assertIn('Arabica Blend 1 kg', texts)
        self.assertIn('Ref. ARB-1000', texts)
        self.assertIn(self.categ.display_name, texts)
        self.assertIn('Code ARB-1000 in Coffee Beans', texts)
        self.assertFalse([text for text in texts if text.startswith('Note:')], 'empty value hides its prefix')
        self.assertIn('Yes', texts)
        type_label = dict(self.product._fields['type']._description_selection(self.env))[self.product.type]
        self.assertIn(type_label, texts)
        # no hide when empty: the element stays as an empty box
        template.element_ids.filtered(lambda e: e.field_path == 'description_sale').hide_if_empty = False
        self.assertEqual(len(template._render_label(self.product, template._render_context())), 7)
        # escaping and line breaks
        template.element_ids[3].text = '<b>Line 1</b>\nLine 2'
        self.assertIn('&lt;b&gt;Line 1&lt;/b&gt;<br/>Line 2', self._texts(template, self.product))

    def test_04_condition_and_partner_address(self):
        template = self._template([
            {'kind': 'field', 'field_path': 'default_code', 'condition_path': 'barcode'},
        ])
        self.assertEqual(self._texts(template, self.product), ['ARB-1000'])
        self.product2.default_code = 'CUP-6'
        self.assertEqual(self._texts(template, self.product2), [])
        rendered = self.address._render_label(self.partner, self.address._render_context())
        text = str(rendered[0]['html'])
        for part in ('Northwind Traders', '45 Market Street', 'Lisbon'):
            self.assertIn(part, text)
        self.assertIn('<br/>', text)

    def test_05_barcodes_fallback_and_cache(self):
        template = self._template([
            {'kind': 'barcode', 'field_path': 'barcode', 'barcode_type': 'EAN13', 'width': 40, 'height': 12},
            {'kind': 'qr', 'text': 'https://shop.example.com/p/{{ default_code }}', 'width': 15, 'height': 15},
        ])
        ctx = template._render_context()
        rendered = template._render_label(self.product, ctx)
        self.assertEqual(len(rendered), 2)
        self.assertTrue(all(el['src'].startswith('data:image/png;base64,') for el in rendered))
        self.assertEqual(len(ctx['barcodes']), 2)
        template._render_label(self.product, ctx)
        self.assertEqual(len(ctx['barcodes']), 2, 'same values are drawn once')
        # an invalid EAN-13 is printed as Code 128 instead of failing
        self.product2.barcode = '12345'
        self.product2.default_code = 'CUP-6'
        rendered = template._render_label(self.product2, ctx)
        self.assertEqual(len(rendered), 2)
        self.assertTrue(rendered[0]['src'])
        self.product2.barcode = False
        self.assertEqual(len(template._render_label(self.product2, ctx)), 1, 'no barcode, no element')
        self.assertTrue(self.env['axb.label.element']._valid_ean(EAN, 'EAN13'))
        self.assertFalse(self.env['axb.label.element']._valid_ean('5901234123458', 'EAN13'))
        self.assertTrue(self.env['axb.label.element']._valid_ean('96385074', 'EAN8'))

    def test_05b_images_and_logo(self):
        png = ('iVBORw0KGgoAAAANSUhEUgAAAAQAAAAECAIAAAAmkwkpAAAAEklEQVR4nGP4z8DAwMDAwMDAAAAmAAH+Tak1AAAAAElFTkSuQmCC')
        self.product.image_1920 = png
        self.env.company.logo = png
        template = self._template([
            {'kind': 'image', 'field_path': 'image_512', 'width': 15, 'height': 15},
            {'kind': 'logo', 'width': 15, 'height': 8},
            {'kind': 'box', 'width': 10, 'height': 10, 'border_width': 0.3},
        ])
        rendered = template._render_label(self.product.with_context(bin_size=True), template._render_context())
        self.assertEqual(len(rendered), 3, 'images print even when the record was read with bin_size')
        self.assertTrue(rendered[0]['src'].startswith('data:image/png;base64,'))
        self.assertTrue(rendered[0]['image'])
        self.assertTrue(rendered[1]['src'].startswith('data:image/png;base64,'))
        self.assertIn('border: 0.30mm solid', rendered[2]['style'])
        self.assertEqual(len(template._render_label(self.product2, template._render_context())), 2,
                         'a product without image prints no image element')
        html = self.env['ir.qweb']._render('axs_label_builder.label_pages', {
            'pages': template._layout([(self.product, 1)]), 'preview': False, 'scale': 1})
        self.assertEqual(str(html).count('src="data:image/png;base64,'), 2)

    def test_06_prices_pricelists_and_promotions(self):
        template = self._template([
            {'kind': 'price', 'price_type': 'price'},
            {'kind': 'price', 'price_type': 'final'},
            {'kind': 'price', 'price_type': 'promo'},
            {'kind': 'price', 'price_type': 'regular'},
        ])
        Pricelist = self.env['product.pricelist']
        none = Pricelist
        texts = self._texts(template, self.product, template._render_context(pricelist=none, promo_pricelist=none))
        self.assertEqual(texts, [self._money(24.5), self._money(24.5)], 'no promotion: price and final only')
        retail = Pricelist.create({'name': 'Retail', 'currency_id': self.currency.id, 'item_ids': [(0, 0, {
            'applied_on': '0_product_variant', 'product_id': self.product.id, 'compute_price': 'fixed',
            'fixed_price': 22.0})]})
        promo = Pricelist.create({'name': 'Summer Sale', 'currency_id': self.currency.id,
                                  'item_ids': [(0, 0, dict(self._percent_rule(20), applied_on='3_global'))]})
        texts = self._texts(template, self.product, template._render_context(pricelist=retail, promo_pricelist=promo))
        self.assertEqual(texts, [self._money(22.0), self._money(19.6), self._money(19.6), self._money(22.0)])
        struck = [el for el in template._render_label(self.product, template._render_context(retail, promo))
                  if 'line-through' in el['style']]
        self.assertEqual(len(struck), 1)
        # a promotion that is not lower is ignored
        promo.item_ids.write(self._percent_rule(-10))
        texts = self._texts(template, self.product, template._render_context(pricelist=retail, promo_pricelist=promo))
        self.assertEqual(texts, [self._money(22.0), self._money(22.0)])
        template.element_ids[0].show_currency = False
        self.assertNotIn(self.currency.symbol, self._texts(template, self.product, template._render_context(retail, promo))[0])

    def test_07_constraints(self):
        with self.assertRaises(ValidationError):
            self._template([{'kind': 'field', 'field_path': 'no_such_field'}])
        with self.assertRaises(ValidationError):
            self._template([{'kind': 'text', 'text': 'Hello {{ categ_id.nothing }}'}])
        with self.assertRaises(ValidationError):
            self._template([{'kind': 'image', 'field_path': 'name'}])
        with self.assertRaises(ValidationError):
            self._template([{'kind': 'field', 'field_path': 'name', 'color': 'red'}])
        with self.assertRaises(ValidationError):
            self.Template.create({'name': 'Too big', 'paper': 'a4', 'label_width': 70, 'label_height': 40,
                                  'cols': 3, 'rows': 8, 'margin_top': 0, 'margin_left': 2, 'gap_x': 0, 'gap_y': 0})
        with self.assertRaises(ValidationError):
            self._template([{'kind': 'field', 'field_path': 'name', 'width': 0}])
        with self.assertRaises(Exception), self.cr.savepoint(), mute_logger('odoo.sql_db'):
            self.Template.create({'name': 'No rows', 'paper': 'a4', 'label_width': 10, 'label_height': 10,
                                  'cols': 1, 'rows': 0})

    def test_08_copy_unlink_and_preview(self):
        copy = self.roll.copy()
        self.assertIn('(copy)', copy.name)
        self.assertEqual(len(copy.element_ids), len(self.roll.element_ids))
        self.assertTrue(copy.paperformat_id)
        self.assertNotEqual(copy.paperformat_id, self.roll.paperformat_id)
        paperformat = copy.paperformat_id
        copy.unlink()
        self.assertFalse(paperformat.exists())
        self.assertIn('Sample Product', str(self.roll.preview_html))
        set_param(self.env, 'axs_label_builder.preview_product_id', self.product.id)
        self.roll.invalidate_recordset(['preview_html'])
        self.assertIn('Arabica Blend 1 kg', str(self.roll.preview_html))

    def test_09_export_and_import(self):
        content = self.shelf._export_xml()
        self.assertIn(b'<label_template', content)
        imported = self.Template._import_xml(content)
        self.assertEqual(imported.name, self.shelf.name)
        self.assertEqual(imported.label_width, 52)
        self.assertEqual(imported.paper, 'label')
        self.assertEqual(len(imported.element_ids), len(self.shelf.element_ids))
        self.assertEqual(sorted(imported.element_ids.mapped('price_type')), sorted(self.shelf.element_ids.mapped('price_type')))
        action = self.shelf.action_export_xml()
        self.assertTrue(action['url'].startswith('/web/content/'))
        wizard = self.env['axb.template.import'].create({'file': base64.b64encode(content).decode(), 'filename': 'shelf.xml'})
        self.assertEqual(wizard.action_import()['res_model'], 'axb.label.template')
        with self.assertRaises(UserError):
            self.Template._import_xml(b'<other/>')
        with self.assertRaises(UserError):
            self.Template._import_xml(b'not xml')
        entity = (b'<?xml version="1.0"?><!DOCTYPE t [<!ENTITY e SYSTEM "file:///etc/passwd">]>'
                  b'<label_template><field name="name">&e;</field></label_template>')
        with self.assertRaises(UserError):
            self.Template._import_xml(entity)
        bad = content.replace(b'<field name="paper">label</field>', b'<field name="paper">poster</field>')
        with self.assertRaises(UserError):
            self.Template._import_xml(bad)

    def test_10_designer_round_trip(self):
        template = self._template([{'kind': 'field', 'field_path': 'name'}, {'kind': 'field', 'field_path': 'barcode'}])
        data = template.designer_data()
        self.assertEqual(len(data['elements']), 2)
        self.assertTrue(data['can_write'])
        self.assertIn(['default_code', self.env['product.product']._fields['default_code'].string], data['fields']['text'])
        self.assertTrue(any(name == 'image_512' for name, _label in data['fields']['image']))
        first, second = data['elements']
        first.update(pos_x=5.25, font_size=12, bold=True, field_path='default_code', unknown='ignored')
        new = {'key': 'n1', 'kind': 'barcode', 'field_path': 'barcode', 'pos_x': 2, 'pos_y': 10, 'width': 30,
               'height': 10, 'barcode_type': 'not-a-type'}
        preview = template.designer_preview([first, new])
        self.assertTrue(preview['n1']['src'].startswith('data:image/png'))
        self.assertIn('SAMPLE-001', preview[first['key']]['html'])
        result = template.designer_save([first, new])
        self.assertEqual(len(result['elements']), 2)
        self.assertNotIn(second['id'], template.element_ids.ids)
        saved = template.element_ids.sorted('sequence')
        self.assertEqual((saved[0].pos_x, saved[0].font_size, saved[0].bold, saved[0].field_path),
                         (5.25, 12, True, 'default_code'))
        self.assertEqual(saved[1].barcode_type, 'auto', 'unknown values fall back to the default')
        with self.assertRaises(ValidationError):
            template.designer_save([dict(new, field_path='nothing_here')])
        action = template.action_open_designer()
        self.assertEqual((action['tag'], action['params']['template_id']), ('axb_label_designer', template.id))


@tagged('post_install', '-at_install', 'axs_label_builder')
class TestPrinting(LabelCase):

    def test_11_wizard_from_products_and_counts(self):
        attribute = self.env['product.attribute'].create({'name': 'Grind', 'value_ids': [
            (0, 0, {'name': 'Whole'}), (0, 0, {'name': 'Fine'})]})
        tmpl = self.env['product.template'].create({'name': 'House Blend', 'attribute_line_ids': [(0, 0, {
            'attribute_id': attribute.id, 'value_ids': [(6, 0, attribute.value_ids.ids)]})]})
        action = self.env['axb.label.print']._action_open('product.template', tmpl.ids)
        wizard = self.env['axb.label.print'].with_context(action['context']).create({'template_id': self.sheet.id})
        self.assertEqual(len(wizard.line_ids), 2)
        self.assertEqual(wizard.label_type, 'product')
        wizard.quantity = 15
        wizard.action_apply_quantity()
        self.assertEqual(wizard.label_count, 30)
        self.assertEqual(wizard.page_count, 2)
        wizard.skip = 13
        self.assertEqual(wizard.page_count, 3)
        wizard.template_id = self.roll
        self.assertEqual(wizard.page_count, 30, 'rolls ignore skipped positions')
        wizard.template_id = self.sheet
        wizard.line_ids[0].quantity = 0
        wizard.action_remove_empty()
        self.assertEqual(len(wizard.line_ids), 1)
        self.assertIn('House Blend', str(wizard.preview_html))
        report = wizard.action_print()
        self.assertEqual(report['report_name'], 'axs_label_builder.report_label')
        self.assertTrue(wizard.action_preview_pdf()['url'].endswith('/%s' % wizard.id))
        html = self.env['ir.actions.report']._render_qweb_html('axs_label_builder.report_label', wizard.ids)[0]
        self.assertIn('class="article"', html.decode(), 'the article keeps the UTF-8 layout around the labels')
        self.assertEqual(html.decode().count('class="axb-label"'), 15)
        self.assertEqual(html.decode().count('class="axb-page"'), 2)
        empty = self.env['axb.label.print'].create({'template_id': self.sheet.id})
        with self.assertRaises(UserError):
            empty.action_print()

    def test_12_partner_labels_and_type_check(self):
        action = self.env['axb.label.print']._action_open('res.partner', self.partner.ids)
        wizard = self.env['axb.label.print'].with_context(action['context']).create({})
        self.assertEqual(wizard.label_type, 'partner')
        self.assertEqual(wizard.template_id.label_type, 'partner')
        self.assertEqual(wizard.line_ids.partner_id, self.partner)
        self.assertIn('Northwind Traders', str(wizard.preview_html))
        wizard.template_id = self.roll
        with self.assertRaises(UserError):
            wizard.action_print()

    def test_13_pdf_page_size(self):
        try:
            from odoo.tools.pdf import PdfReader
        except ImportError:
            from odoo.tools.pdf import PdfFileReader as PdfReader
        # wkhtmltopdf would ask this test server for asset files that exist only in the test transaction and wait
        # for it forever; without a reachable server it prints without the stylesheet, which the page size ignores.
        Report = type(self.env['ir.actions.report'])
        with patch.object(Report, '_get_report_url', lambda report, layout=None: 'http://127.0.0.1:9'):
            self._check_pdf_sizes(PdfReader)

    def _check_pdf_sizes(self, PdfReader):
        for template, expected in ((self.roll, (57, 38)), (self.sheet, (210, 297))):
            wizard = self.env['axb.label.print'].create({
                'template_id': template.id, 'line_ids': [(0, 0, {'product_id': self.product.id, 'quantity': 2})]})
            pdf, _kind = self.env['ir.actions.report'].with_context(force_report_rendering=True)._render_qweb_pdf(
                'axs_label_builder.report_label', wizard.ids)
            reader = PdfReader(io.BytesIO(pdf))
            pages = reader.pages if hasattr(reader, 'pages') else [reader.getPage(i) for i in range(reader.getNumPages())]
            box = pages[0].mediabox if hasattr(pages[0], 'mediabox') else pages[0].mediaBox
            width_mm = float(box.width if hasattr(box, 'width') else box.getWidth()) * 25.4 / 72
            height_mm = float(box.height if hasattr(box, 'height') else box.getHeight()) * 25.4 / 72
            self.assertAlmostEqual(width_mm, expected[0], delta=1.5)
            self.assertAlmostEqual(height_mm, expected[1], delta=1.5)
            self.assertEqual(len(pages), 2 if template == self.roll else 1)

    def test_14_replace_standard_wizard(self):
        tmpl = self.product.product_tmpl_id
        set_param(self.env, 'axs_label_builder.replace_wizard', False)
        self.assertEqual(tmpl.action_open_label_layout()['res_model'], 'product.label.layout')
        set_param(self.env, 'axs_label_builder.replace_wizard', True)
        action = tmpl.action_open_label_layout()
        self.assertEqual(action['res_model'], 'axb.label.print')
        self.assertEqual(self.product.action_open_label_layout()['context']['axb_ids'], self.product.ids)
        settings = self.env['res.config.settings'].create({'axb_replace_wizard': False})
        settings.execute()
        self.assertFalse(get_param_bool(self.env, 'axs_label_builder.replace_wizard'))

    def test_15_user_defaults_and_allowed_templates(self):
        user = new_test_user(self.env, 'label_clerk', groups='base.group_user')
        user.write({'axb_allowed_template_ids': [(6, 0, (self.roll | self.address).ids)],
                    'axb_default_template_id': self.sheet.id})
        Wizard = self.env['axb.label.print'].with_user(user)
        wizard = Wizard.create({'line_ids': [(0, 0, {'product_id': self.product.id})]})
        self.assertEqual(wizard.template_id, self.roll, 'default not allowed: first allowed template')
        self.assertEqual(wizard.allowed_template_ids, self.roll)
        wizard.template_id = self.sheet
        with self.assertRaises(AccessError):
            wizard.action_print()
        user.axb_default_template_id = self.roll
        self.assertEqual(Wizard.create({}).template_id, self.roll)
        admin = self.env.ref('base.user_admin')
        admin.axb_allowed_template_ids = [(6, 0, self.roll.ids)]
        self.assertIn(self.sheet, self.env['axb.label.print'].with_user(admin).create({}).allowed_template_ids)

    def test_16_access_rights_and_companies(self):
        clerk = new_test_user(self.env, 'label_user', groups='base.group_user')
        manager = new_test_user(self.env, 'label_manager', groups='base.group_user,axs_label_builder.group_label_manager')
        with self.assertRaises(AccessError):
            self.Template.with_user(clerk).create({'name': 'Nope', 'label_width': 10, 'label_height': 10})
        with self.assertRaises(AccessError):
            self.roll.with_user(clerk).write({'name': 'Renamed'})
        self.assertFalse(self.roll.with_user(clerk).designer_data()['can_write'])
        with self.assertRaises(AccessError):
            self.roll.with_user(clerk).designer_save([])
        wizard = self.env['axb.label.print'].with_user(clerk).create({
            'template_id': self.roll.id, 'line_ids': [(0, 0, {'product_id': self.product.id})]})
        self.assertEqual(wizard.action_print()['type'], 'ir.actions.report')
        template = self.Template.with_user(manager).create({'name': 'Manager made', 'paper': 'label',
                                                            'label_width': 30, 'label_height': 20})
        self.assertTrue(template.designer_data()['can_write'])
        other = self.env['res.company'].create({'name': 'Second Shop'})
        template.sudo().company_id = other
        self.assertNotIn(template, self.Template.with_user(clerk).search([]))

    def test_17_many_labels(self):
        products = self.env['product.product'].create([
            {'name': 'Bulk %s' % i, 'barcode': '20000%07d' % i, 'default_code': 'B%04d' % i, 'list_price': i}
            for i in range(300)])
        start = perf_counter()
        pages = self.sheet._layout([(product, 4) for product in products])
        elapsed = perf_counter() - start
        self.assertEqual(len(pages), 58)
        self.assertEqual(sum(len(page['labels']) for page in pages), 1200)
        self.assertLess(elapsed, 60)

    def test_18_settings_and_form(self):
        settings = self.env['res.config.settings'].create({
            'axb_preview_product_id': self.product.id, 'axb_preview_partner_id': self.partner.id})
        settings.execute()
        self.assertEqual(self.roll._sample_record(), self.product)
        self.assertEqual(self.address._sample_record(), self.partner)
        self.assertEqual(settings.action_axb_templates()['res_model'], 'axb.label.template')
        with Form(self.Template) as form:
            form.name = 'Form roll'
            form.paper = 'label'
            form.label_width = 40
            form.label_height = 25
            self.assertEqual((form.cols, form.rows, form.margin_top), (1, 1, 0))
        with Form(self.Template) as form:
            form.name = 'Form letter'
            form.paper = 'letter'
            form.label_width = 66
            form.label_height = 25
            self.assertEqual(form.page_width, 215.9)
