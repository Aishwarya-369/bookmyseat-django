import io
import qrcode
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader
from celery import shared_task
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from .models import Booking


def build_ticket_pdf_bytes(bookings):
    """Generates a single PDF e-ticket containing movie, theater, screen, seats, payment ref, and QR code."""
    first = bookings[0]
    theater = first.theater
    movie = first.movie
    user = first.user
    payment = first.payment
    screen_label = getattr(theater, 'screen_name', None) or "Audi 1"

    seat_list = ", ".join(b.seat.seat_number for b in bookings)
    booking_ids = ", ".join(f"BMS-{b.id:05d}" for b in bookings)
    payment_ref = payment.razorpay_payment_id or payment.razorpay_order_id if payment else f"REF-{first.id:05d}"
    total_paid = sum(b.amount_paid for b in bookings)

    qr_payload = (
        f"BookMySeat | Ref:{payment_ref} | IDs:{booking_ids} | "
        f"Movie:{movie.name} | Theater:{theater.name} ({screen_label}) | "
        f"Show:{theater.time.strftime('%d-%b-%Y %I:%M %p')} | Seats:{seat_list} | User:{user.username}"
    )
    qr = qrcode.QRCode(version=1, box_size=8, border=2)
    qr.add_data(qr_payload)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    qr_buffer = io.BytesIO()
    qr_img.save(qr_buffer, format="PNG")
    qr_buffer.seek(0)

    pdf_buffer = io.BytesIO()
    c = canvas.Canvas(pdf_buffer, pagesize=A4)
    width, height = A4

    # Header Banner
    c.setFillColor(colors.HexColor("#18181b"))
    c.rect(40, height - 120, width - 80, 75, fill=1, stroke=0)
    c.setFillColor(colors.HexColor("#dc3545"))
    c.setFont("Helvetica-Bold", 22)
    c.drawString(60, height - 82, "BookMySeat")
    c.setFillColor(colors.white)
    c.setFont("Helvetica", 11)
    c.drawString(60, height - 102, "OFFICIAL VERIFIED E-TICKET")
    c.drawRightString(width - 60, height - 85, f"Booking ID: {booking_ids}")

    # Ticket Card Border
    c.setStrokeColor(colors.HexColor("#d4d4d8"))
    c.setLineWidth(1.2)
    c.rect(40, height - 430, width - 80, 310, fill=0, stroke=1)

    # Movie Title
    c.setFillColor(colors.HexColor("#111827"))
    c.setFont("Helvetica-Bold", 18)
    c.drawString(60, height - 155, movie.name)

    details = [
        ("Passenger", f"{user.username} ({user.email or 'N/A'})"),
        ("Theater & City", f"{theater.name}, {theater.city}"),
        ("Screen", screen_label),
        ("Show Timing", theater.time.strftime("%A, %d %b %Y at %I:%M %p")),
        ("Booked Seats", seat_list),
        ("Total Amount Paid", f"INR {total_paid:.2f}"),
        ("Payment Reference", payment_ref),
    ]

    y = height - 190
    for label, val in details:
        c.setFont("Helvetica-Bold", 10)
        c.setFillColor(colors.HexColor("#6b7280"))
        c.drawString(60, y, f"{label.upper()}:")
        c.setFont("Helvetica-Bold" if label in ("Booked Seats", "Show Timing") else "Helvetica", 11)
        c.setFillColor(colors.HexColor("#dc3545") if label == "Booked Seats" else colors.HexColor("#111827"))
        c.drawString(195, y, str(val))
        y -= 28

    # Embed QR Code on right side of ticket
    c.drawImage(ImageReader(qr_buffer), width - 190, height - 345, width=130, height=130)
    c.setFont("Helvetica", 8)
    c.setFillColor(colors.HexColor("#6b7280"))
    c.drawCentredString(width - 125, height - 358, "Scan at Entry Gate")

    # Footer
    c.setFont("Helvetica-Oblique", 9)
    c.setFillColor(colors.HexColor("#6b7280"))
    c.drawString(60, height - 412, "Please arrive 15 minutes before showtime. Carry a valid ID for verification.")

    c.showPage()
    c.save()
    pdf_buffer.seek(0)
    return pdf_buffer.getvalue()


@shared_task(bind=True, autoretry_for=(Exception,), retry_backoff=True, max_retries=3)
def send_ticket_email_task(self, booking_ids):
    """Asynchronously emails the booking confirmation and attached QR PDF ticket with automatic retry."""
    bookings = list(
        Booking.objects.select_related('user', 'movie', 'theater', 'seat', 'payment')
        .filter(id__in=booking_ids)
        .order_by('seat__seat_number')
    )
    if not bookings:
        return "No bookings found."

    first = bookings[0]
    user = first.user
    if not user.email:
        return "User has no email address."

    theater = first.theater
    movie = first.movie
    screen_label = getattr(theater, 'screen_name', None) or "Audi 1"
    seats_str = ", ".join(b.seat.seat_number for b in bookings)
    total_amount = sum(b.amount_paid for b in bookings)
    ref = first.payment.razorpay_payment_id or first.payment.razorpay_order_id if first.payment else f"BMS-{first.id:05d}"

    pdf_bytes = build_ticket_pdf_bytes(bookings)

    subject = f"BookMySeat E-Ticket Confirmed: {movie.name} ({seats_str})"
    text_body = (
        f"Hi {user.username},\n\n"
        f"Your ticket for {movie.name} at {theater.name} ({screen_label}, {theater.city}) is confirmed!\n"
        f"Showtime: {theater.time.strftime('%d %b %Y, %I:%M %p')}\n"
        f"Seats: {seats_str}\n"
        f"Total Paid: Rs. {total_amount:.2f}\n"
        f"Booking Ref: {ref}\n\n"
        f"Your PDF E-Ticket with QR code is attached.\n"
        f"— BookMySeat Team"
    )
    html_body = f"""
    <div style="font-family: Arial, sans-serif; max-width: 560px; margin: auto; border: 1px solid #e0e0e0; border-radius: 10px; overflow: hidden;">
        <div style="background: #212529; color: #ffffff; padding: 18px 24px;">
            <h2 style="margin: 0;">🎬 BookMySeat E-Ticket Confirmed</h2>
        </div>
        <div style="padding: 24px; background: #ffffff; color: #333333;">
            <p>Hi <strong>{user.username}</strong>,</p>
            <p>Your seats are locked and confirmed! Your printable PDF ticket with QR code is attached to this email.</p>
            <table style="width: 100%; border-collapse: collapse; margin: 16px 0;">
                <tr><td style="padding: 8px; border-bottom: 1px solid #eee;"><strong>Movie</strong></td><td style="padding: 8px; border-bottom: 1px solid #eee;">{movie.name}</td></tr>
                <tr><td style="padding: 8px; border-bottom: 1px solid #eee;"><strong>Theater & Screen</strong></td><td style="padding: 8px; border-bottom: 1px solid #eee;">{theater.name} ({screen_label}, {theater.city})</td></tr>
                <tr><td style="padding: 8px; border-bottom: 1px solid #eee;"><strong>Showtime</strong></td><td style="padding: 8px; border-bottom: 1px solid #eee;">{theater.time.strftime('%d %b %Y, %I:%M %p')}</td></tr>
                <tr><td style="padding: 8px; border-bottom: 1px solid #eee;"><strong>Seats</strong></td><td style="padding: 8px; border-bottom: 1px solid #eee; color: #28a745; font-weight: bold;">{seats_str}</td></tr>
                <tr><td style="padding: 8px; border-bottom: 1px solid #eee;"><strong>Total Paid</strong></td><td style="padding: 8px; border-bottom: 1px solid #eee;">₹{total_amount:.2f}</td></tr>
                <tr><td style="padding: 8px;"><strong>Booking Ref</strong></td><td style="padding: 8px; font-family: monospace;">{ref}</td></tr>
            </table>
        </div>
    </div>
    """

    email = EmailMultiAlternatives(
        subject=subject,
        body=text_body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[user.email],
    )
    email.attach_alternative(html_body, "text/html")
    email.attach(f"BookMySeat_Ticket_{ref}.pdf", pdf_bytes, "application/pdf")
    email.send(fail_silently=False)
    return f"Email sent to {user.email}"