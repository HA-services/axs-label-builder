import math

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from ..models.tools import get_param_int

TYPE_BY_MODEL = {'product.template': 'product', 'product.product': 'product', 'res.partner': 'partner'}


class AxbLabelPrint(models.TransientModel):
    _name = 'axb.label.print'
    _description = 'Print Labels'

    label_type = fields.Selection([('product', 'Product'), ('partner', 'Contact')], required=True,
                                  default='product')
    allowed_template_ids = fields.Many2many('axb.label.template', compute='_compute_allowed_template_ids')
    template_id = fields.Many2one('axb.label.template', string='Template',
                                  domain="[('id', 'in', allowed_template_ids)]")
    template_description = fields.Char(related='template_id.description')
    line_ids = fields.One2many('axb.label.print.line', 'wizard_id', string='Labels')
    quantity = fields.Integer('Labels per Record', default=1)
    skip = fields.Integer('Skip Positions', help='Empty positions left at the start of the first sheet, to reuse a '
                                                 'partly used sheet of labels.')
    pricelist_id = fields.Many2one('product.pricelist', string='Pricelist',
                                   help='Prices printed on the labels. Empty: the sales price of the product.')
    promo_pricelist_id = fields.Many2one('product.pricelist', string='Promotion Pricelist',
                                         help='Fills the promotion price elements, printed only when lower than '
                                              'the price.')
    show_preview = fields.Boolean('Show Preview', default=True)
    label_count = fields.Integer(compute='_compute_counts')
    page_count = fields.Integer(compute='_compute_counts')
    labels_per_page = fields.Integer(related='template_id.labels_per_page')
    template_paper = fields.Selection(related='template_id.paper')
    preview_html = fields.Html(compute='_compute_preview_html', sanitize=False)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        context = self.env.context
        model = context.get('axb_model') or context.get('active_model')
        ids = context.get('axb_ids') or (context.get('active_ids') if model in TYPE_BY_MODEL else None) or []
        label_type = TYPE_BY_MODEL.get(model) or context.get('default_label_type') or res.get('label_type') or 'product'
        res['label_type'] = label_type
        if model in TYPE_BY_MODEL and ids:
            records = self.env[model].browse(ids).exists()
            if model == 'product.template':
                records = records.product_variant_ids
            field = 'partner_id' if label_type == 'partner' else 'product_id'
            res['line_ids'] = [(0, 0, {field: record.id, 'quantity': 1}) for record in records]
        if 'template_id' in fields_list and not res.get('template_id'):
            res['template_id'] = self.env.user._axb_default_template(label_type).id
        if label_type == 'product' and not res.get('pricelist_id'):
            pricelist_id = get_param_int(self.env, 'axs_label_builder.pricelist_id')
            res['pricelist_id'] = self.env['product.pricelist'].browse(pricelist_id).exists().id
        return res

    @api.depends('label_type')
    def _compute_allowed_template_ids(self):
        Template = self.env['axb.label.template']
        for wizard in self:
            wizard.allowed_template_ids = Template.search(self.env.user._axb_template_domain(wizard.label_type))

    @api.onchange('label_type')
    def _onchange_label_type(self):
        if self.template_id.label_type != self.label_type:
            self.template_id = self.env.user._axb_default_template(self.label_type)
        field = 'partner_id' if self.label_type == 'partner' else 'product_id'
        self.line_ids = self.line_ids.filtered(field)

    @api.depends('line_ids.quantity', 'skip', 'template_id')
    def _compute_counts(self):
        for wizard in self:
            wizard.label_count = sum(max(line.quantity, 0) for line in wizard.line_ids)
            per_page = wizard.template_id.labels_per_page or 1
            total = wizard.label_count + wizard._skip() if wizard.label_count else 0
            wizard.page_count = math.ceil(total / per_page) if total else 0

    def _skip(self):
        """Skipped positions: only on sheets, a roll has one label per page."""
        self.ensure_one()
        if self.template_id.paper == 'label':
            return 0
        return max(self.skip, 0)

    def _entries(self, limit=None):
        """(record, quantity) for each line, optionally stopped after a number of labels."""
        entries = []
        count = 0
        for line in self.line_ids:
            record = line.partner_id if self.label_type == 'partner' else line.product_id
            if not record or line.quantity <= 0:
                continue
            quantity = line.quantity
            if limit is not None:
                quantity = min(quantity, limit - count)
                if quantity <= 0:
                    break
            entries.append((record, quantity))
            count += quantity
        return entries

    def _check_template(self):
        self.ensure_one()
        if not self.template_id:
            raise UserError(_('Choose a label template.'))
        if self.template_id.label_type != self.label_type:
            raise UserError(_('The template "%s" is not made for this kind of label.', self.template_id.name))
        allowed = self.env['axb.label.template'].search(self.env.user._axb_template_domain(self.label_type))
        if self.template_id not in allowed:
            raise AccessError(_('You are not allowed to print with the template "%s".', self.template_id.name))

    def _axb_pages(self, limit=None):
        """Pages printed by the report."""
        self.ensure_one()
        self._check_template()
        template = self.template_id
        ctx = template._render_context(pricelist=self.pricelist_id, promo_pricelist=self.promo_pricelist_id)
        skip = self._skip()
        if limit is not None:
            skip = min(skip, limit)
            limit -= skip
        return template._layout(self._entries(limit), skip=skip, ctx=ctx)

    @api.depends('show_preview', 'template_id', 'line_ids.quantity', 'line_ids.product_id', 'line_ids.partner_id',
                 'skip', 'pricelist_id', 'promo_pricelist_id')
    def _compute_preview_html(self):
        for wizard in self:
            if not wizard.show_preview or not wizard.template_id or wizard.template_id.label_type != wizard.label_type:
                wizard.preview_html = False
                continue
            per_page = wizard.template_id.labels_per_page
            limit = per_page if per_page > 1 else 3
            try:
                pages = wizard._axb_pages(limit=limit)
            except (UserError, AccessError):
                wizard.preview_html = False
                continue
            if not pages:
                wizard.preview_html = False
                continue
            scale = 0.6 if wizard.template_id.paper != 'label' else 1.5
            wizard.preview_html = wizard.template_id._render_html(pages, scale=scale)

    # ------------------------------------------------------------------ actions
    def _reopen(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'target': 'new', 'name': _('Print Labels'), 'context': self.env.context}

    def _check_printable(self):
        self.ensure_one()
        self._check_template()
        if not self.label_count:
            raise UserError(_('Add at least one record with a number of labels.'))

    def action_print(self):
        self._check_printable()
        return self.env.ref('axs_label_builder.action_report_label').report_action(self, config=False)

    def action_preview_pdf(self):
        self._check_printable()
        return {'type': 'ir.actions.act_url', 'target': 'new',
                'url': '/report/pdf/axs_label_builder.report_label/%s' % self.id}

    def action_apply_quantity(self):
        self.ensure_one()
        if self.quantity < 0:
            raise UserError(_('The number of labels cannot be negative.'))
        self.line_ids.write({'quantity': self.quantity})
        return self._reopen()

    def action_remove_empty(self):
        self.ensure_one()
        self.line_ids.filtered(lambda line: line.quantity <= 0).unlink()
        return self._reopen()

    def action_edit_template(self):
        self.ensure_one()
        if not self.template_id:
            raise UserError(_('Choose a label template.'))
        return {'type': 'ir.actions.act_window', 'res_model': 'axb.label.template', 'res_id': self.template_id.id,
                'view_mode': 'form', 'target': 'current', 'name': self.template_id.name}

    def action_new_template(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'axb.label.template', 'view_mode': 'form',
                'target': 'current', 'name': _('New Label Template'),
                'context': {'default_label_type': self.label_type}}

    @api.model
    def _action_open(self, model, ids):
        label_type = TYPE_BY_MODEL[model]
        return {
            'type': 'ir.actions.act_window', 'res_model': self._name, 'view_mode': 'form', 'target': 'new',
            'name': _('Print Labels'), 'views': [(False, 'form')],
            'context': {'axb_model': model, 'axb_ids': list(ids), 'default_label_type': label_type},
        }


class AxbLabelPrintLine(models.TransientModel):
    _name = 'axb.label.print.line'
    _description = 'Labels to Print'
    _order = 'sequence, id'

    wizard_id = fields.Many2one('axb.label.print', required=True, ondelete='cascade')
    sequence = fields.Integer(default=10)
    product_id = fields.Many2one('product.product', string='Product')
    partner_id = fields.Many2one('res.partner', string='Contact')
    quantity = fields.Integer('Labels', default=1)
    reference = fields.Char(compute='_compute_reference')

    @api.depends('product_id', 'partner_id')
    def _compute_reference(self):
        for line in self:
            if line.product_id:
                line.reference = line.product_id.barcode or line.product_id.default_code or ''
            else:
                line.reference = line.partner_id.ref or line.partner_id.email or ''
