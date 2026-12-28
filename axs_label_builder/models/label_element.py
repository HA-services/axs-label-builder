import base64
import re

from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import format_amount, format_date, format_datetime, formatLang, html2plaintext
from odoo.tools.mimetypes import guess_mimetype

from .tools import binary_bytes

PLACEHOLDER = re.compile(r'\{\{\s*([\w.]+)\s*\}\}')
COLOR = re.compile(r'#[0-9a-fA-F]{3,8}')
TEXT_KINDS = ('text', 'field', 'price', 'address', 'date')
# Size and position given to a new element of each kind (width, height in mm) and its default field.
KIND_DEFAULTS = {
    'text': (30.0, 5.0, False), 'field': (40.0, 5.0, 'name'), 'price': (25.0, 7.0, False),
    'barcode': (40.0, 12.0, 'barcode'), 'qr': (15.0, 15.0, 'barcode'), 'image': (15.0, 15.0, 'image_512'),
    'logo': (20.0, 8.0, False), 'address': (60.0, 20.0, False), 'date': (25.0, 4.0, False),
    'line': (40.0, 0.3, False), 'box': (30.0, 15.0, False),
}
# Fields the designer may send for an element.
DESIGNER_FIELDS = [
    'name', 'kind', 'field_path', 'text', 'prefix', 'suffix', 'pos_x', 'pos_y', 'width', 'height', 'font_size',
    'bold', 'italic', 'uppercase', 'align', 'valign', 'color', 'background', 'border_width', 'rotation',
    'barcode_type', 'barcode_text', 'price_type', 'show_currency', 'hide_if_empty', 'condition_path',
]


class AxbLabelElement(models.Model):
    _name = 'axb.label.element'
    _description = 'Label Element'
    _order = 'template_id, sequence, id'

    template_id = fields.Many2one('axb.label.template', required=True, ondelete='cascade', index=True)
    label_type = fields.Selection(related='template_id.label_type')
    sequence = fields.Integer(default=10)
    name = fields.Char('Description', help='Shown in the designer list, not printed.')
    kind = fields.Selection([
        ('field', 'Field'), ('text', 'Text'), ('price', 'Price'), ('barcode', 'Barcode'), ('qr', 'QR Code'),
        ('image', 'Image'), ('logo', 'Company Logo'), ('address', 'Address'), ('date', 'Print Date'),
        ('line', 'Line'), ('box', 'Box')], required=True, default='field')
    field_path = fields.Char(
        'Field', help='Technical name of the field to print. Follow relations with a dot, for example categ_id.name.')
    text = fields.Text(help='Fixed text. Insert field values with double braces, for example '
                            'Ref. {{ default_code }}. For barcodes and QR codes, replaces the field.')
    prefix = fields.Char(help='Printed before the value, only when there is a value.')
    suffix = fields.Char(help='Printed after the value, only when there is a value.')
    pos_x = fields.Float('Left (mm)', digits=(6, 2))
    pos_y = fields.Float('Top (mm)', digits=(6, 2))
    width = fields.Float('Width (mm)', default=30.0, digits=(6, 2))
    height = fields.Float('Height (mm)', default=5.0, digits=(6, 2))
    font_size = fields.Float('Font Size (pt)', default=9.0, digits=(4, 1))
    bold = fields.Boolean()
    italic = fields.Boolean()
    uppercase = fields.Boolean()
    align = fields.Selection([('left', 'Left'), ('center', 'Center'), ('right', 'Right')], default='left',
                             required=True)
    valign = fields.Selection([('top', 'Top'), ('middle', 'Middle'), ('bottom', 'Bottom')], default='middle',
                              required=True, string='Vertical Alignment')
    color = fields.Char(default='#000000', help='Text, line and border color, for example #1f2937.')
    background = fields.Char(help='Background color, for example #fef3c7. Empty for none.')
    border_width = fields.Float('Border (mm)', digits=(4, 2), help='0 for no border.')
    rotation = fields.Selection([('0', 'None'), ('90', '90°'), ('180', '180°'), ('270', '270°')], default='0',
                                required=True)
    barcode_type = fields.Selection([
        ('auto', 'Automatic'), ('Code128', 'Code 128'), ('EAN13', 'EAN-13'), ('EAN8', 'EAN-8'),
        ('UPCA', 'UPC-A'), ('Standard39', 'Code 39')], default='auto', required=True,
        help='Automatic uses EAN-13 or EAN-8 for valid numbers of that length and Code 128 otherwise. '
             'A value that is not valid for the chosen type is printed as Code 128.')
    barcode_text = fields.Boolean('Print Digits', help='Print the value under the bars.')
    price_type = fields.Selection([
        ('price', 'Price'), ('final', 'Final price'), ('promo', 'Promotion price'),
        ('regular', 'Regular price, struck through')],
        default='price', required=True,
        help='Price: from the pricelist chosen when printing, or the sales price. Final price: the promotion '
             'price when it is lower, otherwise the price. Promotion price: from the promotion pricelist, printed '
             'only when it is lower. Regular price: printed struck through, only when a lower promotion price '
             'exists.')
    show_currency = fields.Boolean('Currency Symbol', default=True)
    hide_if_empty = fields.Boolean('Hide When Empty', default=True,
                                   help='Prints nothing, not even the prefix or the border, when there is no value.')
    condition_path = fields.Char('Print Only If',
                                 help='Technical name of a field: the element is printed only when that field has '
                                      'a value, for example barcode or is_company.')

    @api.onchange('kind')
    def _onchange_kind(self):
        width, height, path = KIND_DEFAULTS.get(self.kind, (30.0, 5.0, False))
        if self.kind == 'image' and self.label_type == 'partner':
            path = 'image_128'
        self.width, self.height = width, height
        self.field_path = path if self.kind in ('field', 'barcode', 'qr', 'image') else False
        if self.kind == 'price':
            self.font_size, self.bold = 14.0, True
        elif self.kind == 'line':
            self.background = self.color or '#000000'

    # ------------------------------------------------------------------ checks
    def _path_field(self, model, path):
        """Last field of a dotted path, or None when the path does not exist."""
        field = None
        for name in (path or '').split('.'):
            field = model._fields.get(name)
            if field is None:
                return None
            if field.relational:
                model = self.env[field.comodel_name]
        return field

    @api.constrains('field_path', 'text', 'condition_path', 'kind', 'template_id')
    def _check_paths(self):
        for element in self:
            model = self.env[element.template_id.model_name]
            paths = [element.field_path, element.condition_path] + PLACEHOLDER.findall(element.text or '')
            for path in filter(None, paths):
                if element._path_field(model, path) is None:
                    raise ValidationError(_('The field "%(path)s" does not exist on %(model)s.',
                                            path=path, model=model._description))
            if element.kind == 'image' and element.field_path:
                field = element._path_field(model, element.field_path)
                if field.type != 'binary':
                    raise ValidationError(_('An image element needs an image field, such as image_512.'))
            if element.kind == 'address' and element.template_id.label_type != 'partner' and not element.field_path:
                raise ValidationError(_('On product labels, an address element needs a field of a contact, '
                                        'for example company_id.partner_id.'))

    @api.constrains('color', 'background')
    def _check_colors(self):
        for element in self:
            for value in (element.color, element.background):
                if value and not COLOR.fullmatch(value):
                    raise ValidationError(_('Colors are written in hexadecimal, for example #1f2937.'))

    @api.constrains('width', 'height', 'font_size', 'border_width')
    def _check_sizes(self):
        for element in self:
            if element.width <= 0 or element.height <= 0:
                raise ValidationError(_('The width and height of an element must be greater than 0.'))
            if element.font_size <= 0 or element.border_width < 0:
                raise ValidationError(_('The font size must be greater than 0 and the border cannot be negative.'))

    # ------------------------------------------------------------------ values
    def _format(self, field, value, record):
        env = self.env
        if field.type == 'many2one':
            return value.display_name or ''
        if field.type in ('one2many', 'many2many'):
            return ', '.join(name for name in value.mapped('display_name') if name)
        if value in (False, None, ''):
            return ''
        if field.type == 'boolean':
            return _('Yes')
        if field.type == 'selection':
            return dict(field._description_selection(env)).get(value, '')
        if field.type == 'date':
            return format_date(env, value)
        if field.type == 'datetime':
            return format_datetime(env, value)
        if field.type == 'monetary':
            currency = record[field.get_currency_field(record)] if hasattr(field, 'get_currency_field') \
                else record[field.currency_field]
            return format_amount(env, value, currency) if currency else formatLang(env, value)
        if field.type == 'float':
            digits = field.get_digits(env)
            return formatLang(env, value, digits=digits[1] if digits else 2)
        if field.type == 'integer':
            return str(value)
        if field.type == 'html':
            return html2plaintext(value or '').strip()
        return str(value)

    def _value(self, record, path):
        """Printable text of a dotted field path on a record."""
        names = path.split('.')
        current = record
        for name in names[:-1]:
            field = current._fields.get(name)
            if field is None or not field.relational:
                return ''
            current = current.mapped(name) if len(current) != 1 else current[name]
            if not current:
                return ''
        field = current._fields.get(names[-1])
        if field is None:
            return ''
        if len(current) == 1:
            return self._format(field, current[names[-1]], current)
        return ', '.join(filter(None, (self._format(field, rec[names[-1]], rec) for rec in current)))

    def _fill(self, record, text):
        return PLACEHOLDER.sub(lambda match: self._value(record, match.group(1)), text or '')

    def _price_info(self, record, ctx):
        """Prices of a product: (price, regular price, promotion price, currency)."""
        key = (record._name, record.id)
        if key in ctx['prices']:
            return ctx['prices'][key]
        pricelist, promo = ctx.get('pricelist'), ctx.get('promo')
        saved = isinstance(record.id, int)
        currency = record.currency_id or self.env.company.currency_id
        regular = record.lst_price
        if pricelist and saved:
            regular = pricelist._get_product_price(record, 1.0)
            currency = pricelist.currency_id
        promo_price = None
        if promo and saved:
            value = promo._get_product_price(record, 1.0)
            if promo.currency_id != currency:
                value = promo.currency_id._convert(value, currency, self.env.company, ctx['today'])
            if currency.compare_amounts(value, regular) < 0:
                promo_price = value
        info = (regular, promo_price, currency)
        ctx['prices'][key] = info
        return info

    def _money(self, amount, currency):
        if self.show_currency:
            return format_amount(self.env, amount, currency)
        return formatLang(self.env, amount, digits=currency.decimal_places)

    def _barcode_src(self, value, ctx, designer=False):
        kind = 'QR' if self.kind == 'qr' else self.barcode_type
        width_px = max(int(self.width * 12), 60)
        height_px = max(int(self.height * 12), 30)
        if kind == 'QR':
            width_px = height_px = max(width_px, height_px)
        key = (kind, value, width_px, height_px, self.barcode_text)
        if key in ctx['barcodes']:
            return ctx['barcodes'][key]
        report = self.env['ir.actions.report']
        options = {'width': width_px, 'height': height_px, 'humanreadable': 1 if self.barcode_text else 0,
                   'quiet': 0}
        image = None
        for candidate in ([kind, 'Code128'] if kind not in ('Code128', 'QR') else [kind]):
            if candidate == 'auto':
                candidate = {8: 'EAN8', 13: 'EAN13'}.get(len(value), 'Code128') if value.isdigit() else 'Code128'
            if candidate in ('EAN13', 'EAN8', 'UPCA') and not self._valid_ean(value, candidate):
                continue
            try:
                image = report.barcode(candidate, value, **options)
                break
            except Exception:  # noqa: BLE001 - the value does not suit this symbology, try the next one
                continue
        src = 'data:image/png;base64,%s' % base64.b64encode(image).decode() if image else ''
        ctx['barcodes'][key] = src
        return src

    @staticmethod
    def _valid_ean(value, kind):
        length = {'EAN13': 13, 'EAN8': 8, 'UPCA': 12}[kind]
        if not value.isdigit() or len(value) != length:
            return False
        digits = [int(c) for c in value]
        check = digits.pop()
        weights = [3, 1] * 7 if kind != 'EAN13' else [1, 3] * 7
        total = sum(d * w for d, w in zip(digits, weights[:len(digits)]))
        return (10 - total % 10) % 10 == check

    def _image_src(self, data):
        raw = binary_bytes(data)
        if not raw:
            return ''
        mimetype = guess_mimetype(raw, default='image/png')
        if not mimetype.startswith('image/'):
            return ''
        return 'data:%s;base64,%s' % (mimetype, base64.b64encode(raw).decode())

    # ------------------------------------------------------------------ rendering
    def _box_style(self):
        style = ['left: %.2fmm' % self.pos_x, 'top: %.2fmm' % self.pos_y,
                 'width: %.2fmm' % self.width, 'height: %.2fmm' % self.height]
        if self.kind in TEXT_KINDS:
            style += ['font-size: %.1fpt' % self.font_size, 'text-align: %s' % self.align,
                      'color: %s' % (self.color or '#000000')]
            if self.bold:
                style.append('font-weight: bold')
            if self.italic:
                style.append('font-style: italic')
            if self.uppercase:
                style.append('text-transform: uppercase')
        if self.kind == 'line':
            style.append('background-color: %s' % (self.background or self.color or '#000000'))
        elif self.background:
            style.append('background-color: %s' % self.background)
        if self.border_width and self.kind != 'line':
            style.append('border: %.2fmm solid %s' % (self.border_width, self.color or '#000000'))
        if self.rotation and self.rotation != '0':
            style += ['-webkit-transform: rotate(%sdeg)' % self.rotation, 'transform: rotate(%sdeg)' % self.rotation]
        return '; '.join(style) + ';'

    def _text_html(self, text):
        lines = [escape(line) for line in text.split('\n')]
        return Markup('<br/>').join(lines)

    def _render(self, record, ctx, designer=False):
        """One printed element: a dictionary with its style and its html or image, or None."""
        self.ensure_one()
        if self.condition_path and not designer and not self._value(record, self.condition_path):
            return None
        result = {'kind': self.kind, 'style': self._box_style(), 'html': None, 'src': '',
                  'inner': 'vertical-align: %s;' % self.valign, 'struck': False}
        if self.kind in ('line', 'box'):
            return result
        if self.kind in ('barcode', 'qr'):
            value = self._fill(record, self.text) if self.text else self._value(record, self.field_path or '')
            value = value.strip()
            if not value:
                return None if self.hide_if_empty and not designer else result
            result['src'] = self._barcode_src(value, ctx, designer)
            return result if result['src'] or designer else None
        if self.kind in ('image', 'logo'):
            if self.kind == 'logo':
                company = record.company_id if 'company_id' in record._fields and record.company_id else self.env.company
                data = company.with_context(bin_size=False).logo
            else:
                data = self._image_src_field(record)
            result['src'] = self._image_src(data) if data else ''
            if not result['src'] and self.hide_if_empty and not designer:
                return None
            result['image'] = True
            return result
        if self.kind == 'price':
            if 'lst_price' not in record._fields:
                return None
            regular, promo, currency = self._price_info(record, ctx)
            if self.price_type == 'price':
                value = self._money(regular, currency)
            elif self.price_type == 'final':
                value = self._money(promo if promo is not None else regular, currency)
            elif self.price_type == 'promo':
                if promo is None:
                    return None if not designer else dict(result, html=self._text_html(self._money(regular, currency)))
                value = self._money(promo, currency)
            else:
                if promo is None and not designer:
                    return None
                value = self._money(regular, currency)
                result['style'] += ' text-decoration: line-through;'
        elif self.kind == 'address':
            partner = record
            if self.field_path:
                partner = record.mapped(self.field_path) if '.' in self.field_path else record[self.field_path]
            partner = partner[:1] if partner else partner
            if not partner or partner._name != 'res.partner':
                return None
            lines = [partner.name or partner.display_name or '']
            try:
                address = partner._display_address(without_company=True) or ''
            except TypeError:  # Odoo 20 names the option after the contact name
                address = partner._display_address(without_name=True) or ''
            lines += [line for line in address.split('\n') if line.strip() and line.strip() != lines[0]]
            value = '\n'.join(lines)
        elif self.kind == 'date':
            value = format_date(self.env, ctx['today'])
        elif self.kind == 'text':
            value = self._fill(record, self.text)
        else:
            value = self._value(record, self.field_path) if self.field_path else ''
        value = (value or '').strip()
        if not value:
            if self.hide_if_empty and not designer:
                return None
            result['html'] = Markup('')
            return result
        text = '%s%s%s' % (self.prefix or '', value, self.suffix or '')
        result['html'] = self._text_html(text)
        return result

    def _image_src_field(self, record):
        if not self.field_path:
            return False
        names = self.field_path.split('.')
        current = record
        for name in names[:-1]:
            current = current[name][:1] if current else current
        return current[names[-1]] if current and names[-1] in current._fields else False

    # ------------------------------------------------------------------ designer and exchange
    def _designer_vals(self):
        self.ensure_one()
        vals = {name: self[name] for name in DESIGNER_FIELDS}
        vals['id'] = self.id
        vals['key'] = 'e%s' % self.id
        for name in ('field_path', 'text', 'prefix', 'suffix', 'color', 'background', 'condition_path', 'name'):
            vals[name] = vals[name] or ''
        return vals

    @api.model
    def _designer_clean(self, vals):
        """Values sent by the designer, limited to editable fields and converted to their types."""
        clean = {}
        for name in DESIGNER_FIELDS:
            if name not in vals:
                continue
            field = self._fields[name]
            value = vals[name]
            if field.type == 'float':
                value = round(float(value or 0.0), 2)
            elif field.type == 'boolean':
                value = bool(value)
            elif field.type == 'selection':
                keys = [key for key, _label in field._description_selection(self.env)]
                value = value if value in keys else field.default(self) if callable(field.default) else field.default
            else:
                value = value or False
            clean[name] = value
        return clean

    @api.model
    def _exchange_fields(self):
        return ['sequence'] + DESIGNER_FIELDS
