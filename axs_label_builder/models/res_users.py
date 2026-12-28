from odoo import fields, models


class ResUsers(models.Model):
    _inherit = 'res.users'

    axb_allowed_template_ids = fields.Many2many(
        'axb.label.template', 'axb_label_template_users_rel', 'user_id', 'template_id',
        string='Allowed Label Templates',
        help='Templates this user can print. Leave empty to allow all templates. Not applied to administrators.')
    axb_default_template_id = fields.Many2one(
        'axb.label.template', string='Default Product Label', domain=[('label_type', '=', 'product')])
    axb_default_partner_template_id = fields.Many2one(
        'axb.label.template', string='Default Contact Label', domain=[('label_type', '=', 'partner')])

    def _axb_template_domain(self, label_type):
        """Domain of the templates this user can print for a label type."""
        self.ensure_one()
        domain = [('label_type', '=', label_type)]
        user = self.sudo()
        if user.axb_allowed_template_ids and not user.has_group('base.group_system'):
            domain.append(('id', 'in', user.axb_allowed_template_ids.ids))
        return domain

    def _axb_default_template(self, label_type):
        self.ensure_one()
        user = self.sudo()
        default = user.axb_default_template_id if label_type == 'product' else user.axb_default_partner_template_id
        Template = self.env['axb.label.template']
        allowed = Template.search(self._axb_template_domain(label_type))
        if default and default in allowed:
            return default
        return allowed[:1]
