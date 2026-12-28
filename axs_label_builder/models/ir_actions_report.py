from odoo import models

REPORT = 'axs_label_builder.report_label'


class IrActionsReport(models.Model):
    _inherit = 'ir.actions.report'

    def get_paperformat(self):
        paperformat_id = self.env.context.get('axb_paperformat_id')
        if paperformat_id and self.report_name == REPORT:
            paperformat = self.env['report.paperformat'].browse(paperformat_id).exists()
            if paperformat:
                return paperformat
        return super().get_paperformat()

    def _render_qweb_pdf(self, report_ref, res_ids=None, data=None):
        report = self._get_report(report_ref)
        if report.report_name == REPORT and res_ids:
            ids = [res_ids] if isinstance(res_ids, int) else res_ids
            wizard = self.env['axb.label.print'].browse(ids[:1]).exists()
            if wizard.template_id.paperformat_id:
                self = self.with_context(axb_paperformat_id=wizard.template_id.paperformat_id.id)
        return super(IrActionsReport, self)._render_qweb_pdf(report_ref, res_ids=res_ids, data=data)
