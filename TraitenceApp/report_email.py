from __future__ import annotations

import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives

logger = logging.getLogger(__name__)

SITE_URL = "https://traitence.me"

MODULE_SLUGS = {
    "IQ": "logical-reasoning",
    "EQ": "emotional-intelligence",
    "SQ": "verbal-insight",
    "CQ": "pattern-spatial",
    "DMA": "decision-making",
    "PSY": "numerical-reasoning",
    "PA": "big-five",
    "BA": "communication-style",
    "CA": "growth-mindset",
    "DPT": "conflict-style",
    "MR": "resilience",
    "SM": "stress-response",
    "DSC": "habits-discipline",
    "CSE": "self-worth",
    "FA": "focus-attention",
    "RI": "attachment-style",
    "LP": "social-energy",
    "EM": "creative-style",
    "AM": "grit",
    "CLO": "values-compass",
}


def report_url(module_id: str, report_uid: str) -> str:
    slug = MODULE_SLUGS.get(str(module_id or "").upper(), str(module_id or "").lower())
    return f"{SITE_URL}/assessments/{slug}/results/{report_uid}"


def _report_email_content(module_name: str, url: str) -> tuple[str, str, str]:
    subject = f"Your Traitence report is ready: {module_name}"
    text = (
        "Hello,\n\n"
        f"Your {module_name} report is ready. Open the link below to view your full results, "
        "dimension breakdown, and personalised insights on Traitence.\n\n"
        f"View your report: {url}\n\n"
        "You received this message because you completed this assessment on Traitence. "
        "This link is private to your account.\n\n"
        "Regards,\n"
        "Team Traitence\n\n"
        "--\n"
        "© 2026 Traitence · Bengaluru, Karnataka, India\n"
        "Visit website: https://traitence.me\n"
        "Terms and Conditions: https://traitence.me/tac\n"
        "Contact Support: hey@traitence.me\n\n"
        "This is an automated email. Please do not reply to this message.\n"
    )
    html = f"""\
<!doctype html>
<html>
  <body style="margin:0;padding:0;background:#f4f6f3;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f4f6f3;padding:40px 16px;">
      <tr>
        <td align="center">
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background:#ffffff;border:1px solid #e6ece8;border-radius:20px;overflow:hidden;box-shadow:0 16px 40px -24px rgba(22,36,28,0.18);">
            <tr>
              <td style="height:6px;background:#244b37;font-size:0;line-height:0;">&nbsp;</td>
            </tr>
            <tr>
              <td style="padding:36px 40px 8px;">
                <h1 style="margin:0;font-size:24px;font-weight:600;letter-spacing:-0.02em;color:#16241c;">Your report is ready!</h1>
              </td>
            </tr>
            <tr>
              <td style="padding:16px 40px 0;font-size:15px;line-height:1.7;color:#33423a;">Hello,</td>
            </tr>
            <tr>
              <td style="padding:12px 40px 0;font-size:15px;line-height:1.7;color:#5c6b61;">
                Your {module_name} report is ready. Open the button below to view your full results, dimension breakdown, and personalised insights on Traitence.
              </td>
            </tr>
            <tr>
              <td style="padding:28px 40px 0;" align="center">
                <a href="{url}" style="display:inline-block;background:#244b37;color:#ffffff;border-radius:14px;padding:16px 32px;font-size:16px;font-weight:600;text-decoration:none;">View your report</a>
              </td>
            </tr>
            <tr>
              <td style="padding:24px 40px 0;">
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#fbf6ec;border-left:3px solid #d6a752;border-radius:8px;">
                  <tr>
                    <td style="padding:12px 16px;font-size:13px;line-height:1.7;color:#6b5a35;">
                      You received this message because you completed this assessment on Traitence. This link is private to your account.
                    </td>
                  </tr>
                </table>
              </td>
            </tr>
            <tr>
              <td style="padding:28px 40px 32px;font-size:15px;line-height:1.7;color:#33423a;">
                Regards,<br /><span style="font-weight:600;color:#16241c;">Team Traitence</span>
              </td>
            </tr>
            <tr>
              <td style="padding:24px 40px 32px;border-top:1px solid #e6ece8;background:#fafbf9;font-size:12px;line-height:1.9;color:#7a8780;">
                <div>&copy; 2026 Traitence &middot; Bengaluru, Karnataka, India</div>
                <div style="padding-top:6px;">
                  <a href="https://traitence.me" style="color:#244b37;text-decoration:underline;">Visit website</a>
                  <span style="padding:0 8px;color:#c4cfc8;">|</span>
                  <a href="https://traitence.me/tac" style="color:#244b37;text-decoration:underline;">Terms and Conditions</a>
                  <span style="padding:0 8px;color:#c4cfc8;">|</span>
                  <a href="mailto:hey@traitence.me" style="color:#244b37;text-decoration:underline;">Contact Support</a>
                </div>
                <div style="padding-top:10px;color:#98a39c;">This is an automated email. Please do not reply to this message.</div>
              </td>
            </tr>
          </table>
        </td>
      </tr>
    </table>
  </body>
</html>
"""
    return subject, text, html


def send_report_ready_email(email: str, module_id: str, module_name: str, report_uid: str) -> None:
    if not email or "@" not in email or not report_uid:
        return
    url = report_url(module_id, report_uid)
    subject, text, html = _report_email_content(module_name or module_id, url)
    for attempt in range(2):
        try:
            message = EmailMultiAlternatives(subject, text, settings.DEFAULT_FROM_EMAIL, [email])
            message.attach_alternative(html, "text/html")
            sent = message.send()
            if sent == 1:
                logger.info("Report email sent to %s for report %s", email, report_uid)
                return
            logger.error("Report email backend did not accept message for %s (%s)", email, report_uid)
        except Exception:
            logger.exception("Could not send report email to %s for report %s (attempt %s)", email, report_uid, attempt + 1)
