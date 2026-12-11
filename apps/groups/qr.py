"""Crisp, zero-extra-dependency SVG QR code generator (uses reportlab's QR encoder)."""

from reportlab.graphics.barcode import qr


def make_qr_svg(data: str, border: int = 4, size: int = 240) -> str:
    widget = qr.QrCodeWidget(data, barLevel="M")
    widget.qr.make()
    n = widget.qr.getModuleCount()
    total = n + border * 2
    parts = []
    for r in range(n):
        for c in range(n):
            if widget.qr.isDark(r, c):
                parts.append(f"M{c + border},{r + border}h1v1h-1z")
    path_d = "".join(parts)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'width="{size}" height="{size}" shape-rendering="crispEdges" role="img" aria-label="Invite QR code">'
        f'<rect width="{total}" height="{total}" fill="#ffffff"/>'
        f'<path fill="#0f172a" d="{path_d}"/>'
        f"</svg>"
    )
