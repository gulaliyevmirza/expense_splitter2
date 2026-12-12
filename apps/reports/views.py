import csv
import io
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils import timezone

from apps.groups.models import Membership
from apps.groups.views import member_or_404

from .services import build_group_report, build_user_report


def _period(year, month):
    today = timezone.localdate()
    if not (2000 <= year <= today.year + 1 and 1 <= month <= 12):
        raise Http404
    return year, month


@login_required
def index(request):
    today = timezone.localdate()
    year, month = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    memberships = Membership.objects.filter(user=request.user).select_related("group")
    return render(request, "reports/index.html", {"memberships": memberships, "year": year, "month": month, "cur_year": today.year, "cur_month": today.month})


@login_required
def group_report(request, group_id, year, month):
    group, _m = member_or_404(request, group_id)
    year, month = _period(year, month)
    report = build_group_report(group, year, month, request.user)
    report["month_name"] = date(year, month, 1).strftime("%B %Y")
    return render(request, "reports/group_report.html", report)


@login_required
def group_report_csv(request, group_id, year, month):
    group, _m = member_or_404(request, group_id)
    year, month = _period(year, month)
    report = build_group_report(group, year, month, request.user)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Date", "Title", "Category", "Paid by", "Original amount", "Currency", "Rate", f"Amount ({group.base_currency})"])
    for e in report["expenses"]:
        w.writerow([e.date, _safe(e.title), _safe(e.category.name), _safe(e.payer.display_name), e.amount, e.currency, e.fx_rate, e.amount_base])
    w.writerow([])
    w.writerow(["Total", "", "", "", "", "", "", report["total"]])
    resp = HttpResponse(buf.getvalue(), content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="report-{group.pk}-{year}-{month:02d}.csv"'
    return resp


def _safe(text):
    """Neutralize spreadsheet formula injection."""
    text = str(text or "")
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _pdf_fonts():
    """Register DejaVuSans for Azerbaijani/Cyrillic UTF-8 support; fall back to Helvetica."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    reg = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    bold = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
    if reg.exists() and bold.exists():
        if "DejaVuSans" not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont("DejaVuSans", str(reg)))
            pdfmetrics.registerFont(TTFont("DejaVuSans-Bold", str(bold)))
        return "DejaVuSans", "DejaVuSans-Bold"
    return "Helvetica", "Helvetica-Bold"


def _pdf_styles(font_regular, font_bold):
    from reportlab.lib.styles import getSampleStyleSheet

    styles = getSampleStyleSheet()
    for key in ("Normal", "Title", "Heading2", "Heading3"):
        styles[key].fontName = font_bold if key != "Normal" else font_regular
    return styles


@login_required
def group_report_pdf(request, group_id, year, month):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    group, _m = member_or_404(request, group_id)
    year, month = _period(year, month)
    r = build_group_report(group, year, month, request.user)
    cur = group.base_currency
    font_reg, font_bold = _pdf_fonts()
    styles = _pdf_styles(font_reg, font_bold)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, title=f"{group.name} report")
    story = [Paragraph(xml_escape(f"{group.name} — {date(year, month, 1):%B %Y}"), styles["Title"]),
             Paragraph(xml_escape(f"Total spending: {r['total']} {cur}"), styles["Heading3"]), Spacer(1, 8)]

    def table(rows, header):
        t = Table([header] + rows, hAlign="LEFT")
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e3a8a")),
                               ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                               ("FONTNAME", (0, 0), (-1, 0), font_bold),
                               ("FONTNAME", (0, 1), (-1, -1), font_reg),
                               ("GRID", (0, 0), (-1, -1), 0.3, colors.grey)]))
        return t

    story.append(Paragraph("By category", styles["Heading2"]))
    story.append(table([[c["name"], f"{c['total']} {cur}", f"{c['share_pct']}%"] for c in r["categories"]] or [["-", "-", "-"]],
                       ["Category", "Total", "Share"]))
    story.append(Paragraph("By member (paid)", styles["Heading2"]))
    story.append(table([[u.display_name, f"{a} {cur}"] for u, a in r["members"]] or [["-", "-"]], ["Member", "Paid"]))
    story.append(Paragraph("Largest expenses", styles["Heading2"]))
    story.append(table([[str(e.date), e.title, f"{e.amount} {e.currency}", f"{e.amount_base} {cur}"] for e in r["largest"]] or [["-"] * 4],
                       ["Date", "Title", "Original", cur]))
    story.append(Paragraph("Balances at month end", styles["Heading2"]))
    story.append(table([[u.display_name, f"{b} {cur}"] for u, b in r["balances"]] or [["-", "-"]], ["Member", "Balance"]))
    if "me" in r:
        me = r["me"]
        story.append(Paragraph("Your summary", styles["Heading2"]))
        story.append(table([[f"{me['paid']} {cur}", f"{me['owed']} {cur}", f"{me['balance_end']} {cur}"]], ["You paid", "Your share", "Net balance"]))
    doc.build(story)
    resp = HttpResponse(buf.getvalue(), content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="report-{group.pk}-{year}-{month:02d}.pdf"'
    return resp


@login_required
def user_report(request, year, month):
    year, month = _period(year, month)
    report = build_user_report(request.user, year, month)
    report["month_name"] = date(year, month, 1).strftime("%B %Y")
    return render(request, "reports/user_report.html", report)


@login_required
def user_report_csv(request, year, month):
    year, month = _period(year, month)
    r = build_user_report(request.user, year, month)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Group", "Base currency", "You paid", "Your share (owed)", "Settlements paid", "Settlements received", "Month-end balance"])
    for g in r["groups"]:
        me = g["me"]
        w.writerow([_safe(g["group"].name), g["group"].base_currency, me["paid"], me["owed"], me["settled_out"], me["settled_in"], me["balance_end"]])
    resp = HttpResponse(buf.getvalue(), content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="personal-report-{year}-{month:02d}.csv"'
    return resp


@login_required
def user_report_pdf(request, year, month):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    year, month = _period(year, month)
    r = build_user_report(request.user, year, month)
    font_reg, font_bold = _pdf_fonts()
    styles = _pdf_styles(font_reg, font_bold)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, title=f"Personal report {year}-{month:02d}")
    story = [
        Paragraph(xml_escape(f"Personal Monthly Report — {date(year, month, 1):%B %Y}"), styles["Title"]),
        Paragraph(xml_escape(f"User: {request.user.display_name}"), styles["Heading3"]),
        Spacer(1, 8),
    ]
    rows = [
        [g["group"].name, g["group"].base_currency, str(g["me"]["paid"]), str(g["me"]["owed"]), str(g["me"]["balance_end"])]
        for g in r["groups"]
    ] or [["-", "-", "-", "-", "-"]]
    t = Table([["Group", "Currency", "You paid", "Your share", "Net balance"]] + rows, hAlign="LEFT")
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e3a8a")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), font_bold),
        ("FONTNAME", (0, 1), (-1, -1), font_reg),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.grey),
    ]))
    story.append(t)
    doc.build(story)
    resp = HttpResponse(buf.getvalue(), content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="personal-report-{year}-{month:02d}.pdf"'
    return resp
