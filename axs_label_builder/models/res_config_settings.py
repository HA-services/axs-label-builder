from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    axb_replace_wizard = fields.Boolean(
        'Replace Standard Print Labels', config_parameter='axs_label_builder.replace_wizard',
        help='The Print Labels button of products opens the Label Builder instead of the standard label wizard.')
    axb_preview_product_id = fields.Many2one(
        'product.product', string='Preview Product', config_parameter='axs_label_builder.preview_product_id',
        help='Product shown in template previews and in the designer. Empty: sample data.')
    axb_preview_partner_id = fields.Many2one(
        'res.partner', string='Preview Contact', config_parameter='axs_label_builder.preview_partner_id',
        help='Contact shown in previews of contact labels. Empty: sample data.')
    axb_preview_pricelist_id = fields.Many2one(
        'product.pricelist', string='Preview Pricelist', config_parameter='axs_label_builder.preview_pricelist_id')
    axb_preview_promo_pricelist_id = fields.Many2one(
        'product.pricelist', string='Preview Promotion Pricelist',
        config_parameter='axs_label_builder.preview_promo_pricelist_id')
    axb_default_pricelist_id = fields.Many2one(
        'product.pricelist', string='Default Label Pricelist', config_parameter='axs_label_builder.pricelist_id',
        help='Pricelist proposed when printing product labels. Empty: the sales price.')

    def action_axb_templates(self):
        return self.env['ir.actions.act_window']._for_xml_id('axs_label_builder.action_label_template')
