from odoo import _, fields, models
from odoo.exceptions import UserError

from ..models.tools import binary_bytes


class AxbTemplateImport(models.TransientModel):
    _name = 'axb.template.import'
    _description = 'Import Label Template'

    file = fields.Binary(required=True)
    filename = fields.Char()

    def action_import(self):
        self.ensure_one()
        if not self.file:
            raise UserError(_('Choose the template file to import.'))
        template = self.env['axb.label.template']._import_xml(binary_bytes(self.file))
        return {'type': 'ir.actions.act_window', 'res_model': 'axb.label.template', 'res_id': template.id,
                'view_mode': 'form', 'target': 'current', 'name': template.name}
