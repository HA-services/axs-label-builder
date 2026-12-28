from odoo import models

from .tools import get_param_bool


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    def action_open_label_layout(self):
        if get_param_bool(self.env, 'axs_label_builder.replace_wizard'):
            return self.env['axb.label.print']._action_open('product.template', self.ids)
        return super().action_open_label_layout()


class ProductProduct(models.Model):
    _inherit = 'product.product'

    def action_open_label_layout(self):
        if get_param_bool(self.env, 'axs_label_builder.replace_wizard'):
            return self.env['axb.label.print']._action_open('product.product', self.ids)
        return super().action_open_label_layout()
