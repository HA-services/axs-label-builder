import logging
import math
import re
from xml.etree import ElementTree

from lxml import etree

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .label_element import KIND_DEFAULTS
from .tools import get_param_int

_logger = logging.getLogger(__name__)

PAPERS = {'a4': (210.0, 297.0), 'letter': (215.9, 279.4)}
LABEL_MODELS = {'product': 'product.product', 'partner': 'res.partner'}
# Fields saved in the exchange file of a template, in that order.
EXCHANGE_TEMPLATE_FIELDS = [
    'name', 'label_type', 'description', 'paper', 'page_width', 'page_height', 'label_width', 'label_height',
    'cols', 'rows', 'margin_top', 'margin_left', 'gap_x', 'gap_y', 'font_family', 'label_border', 'background',
    'sequence',
]


class AxbLabelTemplate(models.Model):
    _name = 'axb.label.template'
    _description = 'Label Template'
    _order = 'label_type, sequence, name, id'

    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    description = fields.Char(help='Shown in the print wizard, for example the label stock reference.')
    company_id = fields.Many2one('res.company', string='Company',
                                 help='Leave empty to use the template in every company.')
    label_type = fields.Selection([('product', 'Product'), ('partner', 'Contact')], string='Label Type',
                                  required=True, default='product')
    model_name = fields.Char(compute='_compute_model_name')
    paper = fields.Selection([
        ('a4', 'A4 sheet'), ('letter', 'Letter sheet'), ('custom', 'Custom sheet'),
        ('label', 'Label roll (one label per page)')], required=True, default='a4')
    page_width = fields.Float('Page Width (mm)', default=210.0, digits=(6, 1))
    page_height = fields.Float('Page Height (mm)', default=297.0, digits=(6, 1))
    label_width = fields.Float('Label Width (mm)', required=True, default=63.5, digits=(6, 1))
    label_height = fields.Float('Label Height (mm)', required=True, default=38.1, digits=(6, 1))
    cols = fields.Integer('Columns', required=True, default=3)
    rows = fields.Integer('Rows', required=True, default=7)
    margin_top = fields.Float('Top Margin (mm)', default=15.0, digits=(6, 2))
    margin_left = fields.Float('Left Margin (mm)', default=7.0, digits=(6, 2))
    gap_x = fields.Float('Horizontal Gap (mm)', default=2.5, digits=(6, 2), help='Space between two columns.')
    gap_y = fields.Float('Vertical Gap (mm)', default=0.0, digits=(6, 2), help='Space between two rows.')
    font_family = fields.Selection([
        ('sans', 'Sans serif'), ('serif', 'Serif'), ('mono', 'Monospace')], default='sans', required=True)
    label_border = fields.Boolean('Print Label Outline',
                                  help='Draws the outline of every label. Useful for a test print on plain paper.')
    background = fields.Char('Background Color', help='Hexadecimal color, for example #fff8e1. Empty for none.')
    element_ids = fields.One2many('axb.label.element', 'template_id', string='Elements', copy=True)
    element_count = fields.Integer(compute='_compute_element_count')
    labels_per_page = fields.Integer(compute='_compute_labels_per_page')
    paperformat_id = fields.Many2one('report.paperformat', string='Paper Format', copy=False, readonly=True,
                                     ondelete='set null')
    preview_html = fields.Html(compute='_compute_preview_html', sanitize=False)

    _positive_grid = models.Constraint(
        'CHECK(cols > 0 AND rows > 0)',
        'Columns and rows must be at least 1.',
    )
    _positive_size = models.Constraint(
        'CHECK(label_width > 0 AND label_height > 0)',
        'The label size must be greater than 0.',
    )

    @api.depends('label_type')
    def _compute_model_name(self):
        for template in self:
            template.model_name = LABEL_MODELS.get(template.label_type)

    @api.depends('element_ids')
    def _compute_element_count(self):
        for template in self:
            template.element_count = len(template.element_ids)

    @api.depends('cols', 'rows', 'paper')
    def _compute_labels_per_page(self):
        for template in self:
            template.labels_per_page = 1 if template.paper == 'label' else template.cols * template.rows

    @api.onchange('paper')
    def _onchange_paper(self):
        if self.paper in PAPERS:
            self.page_width, self.page_height = PAPERS[self.paper]
        elif self.paper == 'label':
            self.cols = self.rows = 1
            self.margin_top = self.margin_left = self.gap_x = self.gap_y = 0.0

    # ------------------------------------------------------------------ geometry
    def _page_size(self):
        self.ensure_one()
        if self.paper in PAPERS:
            return PAPERS[self.paper]
        if self.paper == 'label':
            return self.label_width, self.label_height
        return self.page_width, self.page_height

    def _grid(self):
        """Columns, rows, margins and gaps used for the layout."""
        self.ensure_one()
        if self.paper == 'label':
            return 1, 1, 0.0, 0.0, 0.0, 0.0
        return self.cols, self.rows, self.margin_top, self.margin_left, self.gap_x, self.gap_y

    @api.constrains('paper', 'page_width', 'page_height', 'label_width', 'label_height', 'cols', 'rows',
                    'margin_top', 'margin_left', 'gap_x', 'gap_y')
    def _check_fits(self):
        for template in self:
            width, height = template._page_size()
            cols, rows, top, left, gap_x, gap_y = template._grid()
            if width <= 0 or height <= 0:
                raise ValidationError(_('The page size of "%s" must be greater than 0.', template.name))
            if min(top, left, gap_x, gap_y) < 0:
                raise ValidationError(_('Margins and gaps cannot be negative.'))
            used_w = left + cols * template.label_width + (cols - 1) * gap_x
            used_h = top + rows * template.label_height + (rows - 1) * gap_y
            if used_w > width + 0.05 or used_h > height + 0.05:
                raise ValidationError(_(
                    'The labels of "%(name)s" do not fit on the page: they need %(need_w).1f x %(need_h).1f mm '
                    'and the page is %(page_w).1f x %(page_h).1f mm.',
                    name=template.name, need_w=used_w, need_h=used_h, page_w=width, page_h=height))

    @api.constrains('background')
    def _check_background(self):
        for template in self:
            if template.background and not re.fullmatch(r'#[0-9a-fA-F]{3,8}', template.background):
                raise ValidationError(_('Colors are written in hexadecimal, for example #fff8e1.'))

    # ------------------------------------------------------------------ paper format
    def _paperformat_vals(self):
        self.ensure_one()
        width, height = self._page_size()
        vals = {
            'name': _('Label: %s', self.name), 'orientation': 'Portrait', 'margin_top': 0, 'margin_bottom': 0,
            'margin_left': 0, 'margin_right': 0, 'header_line': False, 'header_spacing': 0, 'dpi': 96,
            'disable_shrinking': True,
        }
        if self.paper == 'a4':
            vals.update(format='A4')
        elif self.paper == 'letter':
            vals.update(format='Letter')
        else:
            vals.update(format='custom', page_width=int(math.ceil(width)), page_height=int(math.ceil(height)))
        return vals

    def _sync_paperformat(self):
        for template in self:
            vals = template._paperformat_vals()
            if template.paperformat_id:
                template.paperformat_id.sudo().write(vals)
            else:
                template.paperformat_id = self.env['report.paperformat'].sudo().create(vals)

    @api.model_create_multi
    def create(self, vals_list):
        templates = super().create(vals_list)
        templates._sync_paperformat()
        return templates

    def write(self, vals):
        res = super().write(vals)
        if set(vals) & {'name', 'paper', 'page_width', 'page_height', 'label_width', 'label_height'}:
            self._sync_paperformat()
        return res

    def unlink(self):
        formats = self.paperformat_id
        res = super().unlink()
        formats.sudo().unlink()
        return res

    def copy_data(self, default=None):
        vals_list = super().copy_data(default=default)
        for template, vals in zip(self, vals_list):
            if not (default or {}).get('name'):
                vals['name'] = _('%s (copy)', template.name)
        return vals_list

    # ------------------------------------------------------------------ rendering
    def _sample_record(self):
        """The record shown in previews: the one chosen in Settings, otherwise unsaved sample data."""
        self.ensure_one()
        if self.label_type == 'partner':
            partner_id = get_param_int(self.env, 'axs_label_builder.preview_partner_id')
            partner = self.env['res.partner'].browse(partner_id).exists()
            if partner:
                return partner
            company = self.env.company
            return self.env['res.partner'].new({
                'name': _('Sample Contact'), 'street': '12 Harbour Road', 'city': 'Springfield', 'zip': '10115',
                'country_id': company.country_id.id, 'phone': '+1 555 0100', 'email': 'contact@example.com',
                'ref': 'C-0001',
            })
        product_id = get_param_int(self.env, 'axs_label_builder.preview_product_id')
        product = self.env['product.product'].browse(product_id).exists()
        if product:
            return product
        return self.env['product.product'].new({
            'name': _('Sample Product'), 'default_code': 'SAMPLE-001', 'barcode': '5901234123457',
            'list_price': 19.99,
        })

    def _render_context(self, pricelist=None, promo_pricelist=None):
        if pricelist is None:
            pricelist = self.env['product.pricelist'].browse(
                get_param_int(self.env, 'axs_label_builder.preview_pricelist_id')).exists()
        if promo_pricelist is None:
            promo_pricelist = self.env['product.pricelist'].browse(
                get_param_int(self.env, 'axs_label_builder.preview_promo_pricelist_id')).exists()
        return {'pricelist': pricelist, 'promo': promo_pricelist, 'barcodes': {}, 'prices': {},
                'today': fields.Date.context_today(self)}

    def _font_css(self):
        return {
            'sans': "'Helvetica Neue', Helvetica, Arial, 'DejaVu Sans', sans-serif",
            'serif': "Georgia, 'Times New Roman', 'DejaVu Serif', serif",
            'mono': "'Courier New', 'DejaVu Sans Mono', monospace",
        }[self.font_family or 'sans']

    def _label_style(self):
        self.ensure_one()
        style = 'width: %.2fmm; height: %.2fmm; font-family: %s;' % (
            self.label_width, self.label_height, self._font_css())
        if self.background:
            style += ' background-color: %s;' % self.background
        if self.label_border:
            style += ' outline: 0.2mm solid #9ca3af; outline-offset: -0.1mm;'
        return style

    def _render_label(self, record, ctx, tolerant=False):
        """Rendered elements of one label: a list of dictionaries used by the QWeb templates.

        :param tolerant: skip an element that cannot be rendered instead of failing (previews)
        """
        self.ensure_one()
        # The web client reads binary fields as sizes; labels need their content.
        record = record.with_context(bin_size=False, bin_size_image=False)
        elements = self.element_ids.with_context(bin_size=False, bin_size_image=False)
        result = []
        for element in elements.sorted(lambda e: (e.sequence, e.id)):
            try:
                rendered = element._render(record, ctx)
            except Exception:  # noqa: BLE001
                if not tolerant:
                    raise
                _logger.warning('Label element %s of template %s could not be rendered', element.id, self.id,
                                exc_info=True)
                continue
            if rendered:
                result.append(rendered)
        return result

    def _layout(self, entries, skip=0, ctx=None):
        """Pages of labels.

        :param entries: list of (record, number of labels)
        :param skip: empty positions left at the start of the first page
        :return: list of pages; a page is a dictionary with its style and its labels (style, elements)
        """
        self.ensure_one()
        ctx = ctx or self._render_context()
        cols, rows, top, left, gap_x, gap_y = self._grid()
        per_page = cols * rows
        width, height = self._page_size()
        page_style = 'width: %.2fmm; height: %.2fmm;' % (width, height - 0.5)
        label_style = self._label_style()
        cache = {}
        positions = [None] * max(skip, 0)
        for record, quantity in entries:
            if quantity <= 0:
                continue
            key = (record._name, record.id)
            if key not in cache:
                cache[key] = self._render_label(record, ctx)
            positions.extend([cache[key]] * quantity)
        pages = []
        for start in range(0, len(positions), per_page):
            labels = []
            for index, elements in enumerate(positions[start:start + per_page]):
                if elements is None:
                    continue
                row, col = divmod(index, cols)
                style = 'left: %.2fmm; top: %.2fmm; %s' % (
                    left + col * (self.label_width + gap_x), top + row * (self.label_height + gap_y), label_style)
                labels.append({'style': style, 'elements': elements})
            pages.append({'style': page_style, 'labels': labels})
        return pages

    def _render_html(self, pages, scale=1.0):
        return self.env['ir.qweb']._render('axs_label_builder.label_pages', {
            'pages': pages, 'scale': scale, 'preview': True,
        })

    @api.depends('element_ids', 'element_ids.kind', 'element_ids.field_path', 'element_ids.text',
                 'element_ids.pos_x', 'element_ids.pos_y', 'element_ids.width', 'element_ids.height',
                 'label_width', 'label_height', 'background', 'label_border', 'font_family', 'label_type')
    def _compute_preview_html(self):
        for template in self:
            if not template.label_width or not template.label_height:
                template.preview_html = False
                continue
            elements = template._render_label(template._sample_record(), template._render_context(), tolerant=True)
            template.preview_html = template.env['ir.qweb']._render('axs_label_builder.label_single', {
                'label': {'style': 'left: 0; top: 0; ' + template._label_style(), 'elements': elements},
                'width': template.label_width, 'height': template.label_height,
            })

    # ------------------------------------------------------------------ designer
    def _designer_fields(self):
        """Fields that can be printed, for the designer and the element form."""
        self.ensure_one()
        model = self.env[self.model_name]
        text_types = {'char', 'text', 'integer', 'float', 'monetary', 'boolean', 'selection', 'date', 'datetime',
                      'many2one', 'many2many', 'html'}
        skip = ('message_', 'activity_', 'website_message', 'has_message', '__', 'access_')
        result = {'text': [], 'image': []}
        for name, field in sorted(model._fields.items(), key=lambda item: item[1].string or item[0]):
            if name.startswith(skip) or name in ('id', 'create_uid', 'write_uid', 'create_date', 'write_date'):
                continue
            if field.type == 'binary' and (name.startswith('image') or name in ('avatar_128', 'avatar_256')):
                result['image'].append([name, field.string])
            elif field.type in text_types:
                result['text'].append([name, field.string])
        return result

    def designer_data(self):
        self.ensure_one()
        return {
            'id': self.id, 'name': self.name, 'label_type': self.label_type,
            'width': self.label_width, 'height': self.label_height, 'background': self.background or '',
            'font': self._font_css(),
            'can_write': self._can_write(),
            'elements': [element._designer_vals() for element in self.element_ids.sorted(lambda e: (e.sequence, e.id))],
            'fields': self._designer_fields(),
            'defaults': {kind: [width, height, 'image_128' if kind == 'image' and self.label_type == 'partner' else path]
                         for kind, (width, height, path) in KIND_DEFAULTS.items()},
            'selections': {
                name: [list(item) for item in self.env['axb.label.element']._fields[name]._description_selection(self.env)]
                for name in ('kind', 'align', 'valign', 'rotation', 'barcode_type', 'price_type')
            },
        }

    def _can_write(self):
        if hasattr(self, 'has_access'):
            return self.has_access('write')
        if not self.check_access_rights('write', raise_exception=False):
            return False
        try:
            self.check_access_rule('write')
        except Exception:  # noqa: BLE001
            return False
        return True

    def designer_preview(self, elements):
        """Rendered content of unsaved elements, for the designer canvas."""
        self.ensure_one()
        record = self._sample_record().with_context(bin_size=False, bin_size_image=False)
        ctx = self._render_context()
        result = {}
        Element = self.env['axb.label.element']
        for vals in elements:
            key = vals.get('key')
            clean = Element._designer_clean(vals)
            element = Element.new(dict(clean, template_id=self.id))
            try:
                rendered = element._render(record, ctx, designer=True)
            except Exception:  # noqa: BLE001 - shown as an empty element while it is being edited
                rendered = None
            result[key] = {'html': str(rendered['html']) if rendered and rendered.get('html') else '',
                           'src': rendered.get('src', '') if rendered else '',
                           'inner': rendered.get('inner', '') if rendered else ''}
        return result

    def designer_save(self, elements):
        """Save the elements edited in the designer: create, update and delete in one call."""
        self.ensure_one()
        Element = self.env['axb.label.element']
        keep = []
        commands = []
        for sequence, vals in enumerate(elements, start=1):
            clean = dict(Element._designer_clean(vals), sequence=sequence)
            element_id = vals.get('id')
            if isinstance(element_id, int) and element_id in self.element_ids.ids:
                keep.append(element_id)
                commands.append((1, element_id, clean))
            else:
                commands.append((0, 0, clean))
        commands += [(2, element_id) for element_id in self.element_ids.ids if element_id not in keep]
        self.write({'element_ids': commands})
        return self.designer_data()

    def action_open_designer(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.client', 'tag': 'axb_label_designer', 'name': _('Designer: %s', self.name),
            'params': {'template_id': self.id},
        }

    # ------------------------------------------------------------------ exchange file
    def _export_xml(self):
        self.ensure_one()
        root = ElementTree.Element('label_template', version='1')
        for name in EXCHANGE_TEMPLATE_FIELDS:
            value = self[name]
            if value not in (False, None, ''):
                ElementTree.SubElement(root, 'field', name=name).text = str(value)
        Element = self.env['axb.label.element']
        for element in self.element_ids.sorted(lambda e: (e.sequence, e.id)):
            node = ElementTree.SubElement(root, 'element')
            for name in Element._exchange_fields():
                value = element[name]
                if value not in (False, None, ''):
                    ElementTree.SubElement(node, 'field', name=name).text = str(value)
        ElementTree.indent(root) if hasattr(ElementTree, 'indent') else None
        return b'<?xml version="1.0" encoding="utf-8"?>\n' + ElementTree.tostring(root, encoding='utf-8')

    def action_export_xml(self):
        self.ensure_one()
        filename = '%s.xml' % re.sub(r'[^\w\-]+', '_', self.name).strip('_')
        attachment = self.env['ir.attachment'].create({
            'name': filename, 'raw': self._export_xml(), 'mimetype': 'application/xml',
            'res_model': self._name, 'res_id': self.id,
        })
        return {'type': 'ir.actions.act_url', 'target': 'self',
                'url': '/web/content/%s?download=true' % attachment.id}

    @api.model
    def _import_xml(self, content):
        parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)
        try:
            root = etree.fromstring(content, parser=parser)
        except (etree.XMLSyntaxError, ValueError) as error:
            raise UserError(_('This file is not a label template: %s', error)) from None
        if root.tag != 'label_template':
            raise UserError(_('This file is not a label template exported from the Label Builder.'))
        Element = self.env['axb.label.element']

        def read(node, model, allowed):
            vals = {}
            for child in node.findall('field'):
                name = child.get('name')
                if name not in allowed:
                    continue
                field = model._fields[name]
                text = child.text or ''
                if field.type == 'boolean':
                    vals[name] = text == 'True'
                elif field.type == 'integer':
                    vals[name] = int(float(text))
                elif field.type == 'float':
                    vals[name] = float(text)
                elif field.type == 'selection':
                    keys = [key for key, _label in field._description_selection(self.env)]
                    if text not in keys:
                        raise UserError(_('The value "%(value)s" is not valid for %(field)s.', value=text,
                                          field=field.string))
                    vals[name] = text
                else:
                    vals[name] = text
            return vals

        vals = read(root, self, EXCHANGE_TEMPLATE_FIELDS)
        if not vals.get('name'):
            raise UserError(_('The file does not contain a template name.'))
        vals['element_ids'] = [(0, 0, read(node, Element, Element._exchange_fields()))
                               for node in root.findall('element')]
        return self.create(vals)
