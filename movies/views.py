import csv
import hmac
import hashlib
import json
import uuid
import razorpay
from datetime import timedelta, datetime
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.models import User
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from django.conf import settings
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.db import transaction
from django.db.models import Q, Count, Sum, Avg
from django.db.models.functions import TruncDate, TruncMonth, ExtractHour
from django.views.decorators.csrf import csrf_exempt
from .models import Movie, Theater, Seat, Booking, Genre, Language, Payment, Review
from .tasks import send_ticket_email_task, build_ticket_pdf_bytes


def release_expired_locks():
    """Releases expired 2-minute seat reservations and marks stale pending orders expired."""
    now = timezone.now()
    Seat.objects.filter(
        is_booked=False,
        locked_until__isnull=False,
        locked_until__lte=now
    ).update(locked_by=None, locked_until=None)

    Payment.objects.filter(
        status='PENDING',
        expires_at__lte=now
    ).update(status='EXPIRED')


def release_payment_seats(payment):
    """Releases any seats currently locked by the payment's user that are not yet booked."""
    for seat in payment.seats.all():
        if not seat.is_booked and seat.locked_by == payment.user:
            seat.release_lock()


def send_booking_confirmation_email(user, theater, seat_numbers, total_amount, order_id):
    """Fallback plain/HTML email helper if PDF task is bypassed."""
    if not user.email:
        return
    seats_str = ", ".join(seat_numbers)
    subject = f"BookMySeat Ticket Confirmed: {theater.movie.name} ({seats_str})"
    plain_message = (
        f"Hi {user.username},\n\n"
        f"Your ticket booking on BookMySeat is confirmed!\n\n"
        f"Movie: {theater.movie.name}\n"
        f"Theater: {theater.name} ({theater.city})\n"
        f"Showtime: {theater.time.strftime('%d %b %Y, %I:%M %p')}\n"
        f"Seats: {seats_str}\n"
        f"Total Paid: Rs. {total_amount}\n"
        f"Order ID: {order_id}\n\n"
        f"Enjoy your movie!\n"
        f"— BookMySeat Team"
    )
    send_mail(
        subject=subject,
        message=plain_message,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[user.email],
        fail_silently=True,
    )


def finalize_payment_atomic(payment_id, razorpay_payment_id, razorpay_signature):
    """
    Idempotent atomic confirmation:
    - Locks Payment and Seat rows with select_for_update()
    - If Payment is already SUCCESS, returns existing booking info without duplicating records
    - Marks seats booked, creates Booking rows once, and dispatches confirmation email
    """
    with transaction.atomic():
        payment = Payment.objects.select_for_update().select_related(
            'user', 'theater', 'theater__movie'
        ).get(id=payment_id)

        if payment.status == 'SUCCESS':
            existing_seats = list(
                Booking.objects.filter(payment=payment).values_list('seat__seat_number', flat=True)
            )
            return True, "already_confirmed", existing_seats

        seat_ids = list(payment.seats.values_list('id', flat=True))
        locked_seats = list(Seat.objects.select_for_update().filter(id__in=seat_ids).order_by('seat_number'))

        for seat in locked_seats:
            if seat.is_booked or Booking.objects.filter(seat=seat).exists():
                payment.status = 'FAILED'
                payment.save(update_fields=['status'])
                release_payment_seats(payment)
                return False, f"Seat {seat.seat_number} was already booked by another customer.", []

        seat_numbers = []
        created_booking_ids = []
        for seat in locked_seats:
            seat.is_booked = True
            seat.locked_by = None
            seat.locked_until = None
            seat.save(update_fields=['is_booked', 'locked_by', 'locked_until'])

            booking, created = Booking.objects.get_or_create(
                seat=seat,
                defaults={
                    'user': payment.user,
                    'movie': payment.theater.movie,
                    'theater': payment.theater,
                    'payment': payment,
                    'amount_paid': payment.theater.price,
                }
            )
            seat_numbers.append(seat.seat_number)
            if created:
                created_booking_ids.append(booking.id)

        payment.razorpay_payment_id = razorpay_payment_id
        payment.razorpay_signature = razorpay_signature
        payment.status = 'SUCCESS'
        payment.save(update_fields=['razorpay_payment_id', 'razorpay_signature', 'status'])

    if created_booking_ids:
        try:
            send_ticket_email_task.delay(created_booking_ids)
        except Exception:
            try:
                send_ticket_email_task(created_booking_ids)
            except Exception:
                send_booking_confirmation_email(
                    user=payment.user,
                    theater=payment.theater,
                    seat_numbers=seat_numbers,
                    total_amount=payment.amount,
                    order_id=payment.razorpay_order_id,
                )

    return True, "confirmed", seat_numbers


def create_razorpay_order(amount_rupees):
    """Creates a Razorpay order if API keys are set, otherwise returns a test order ID."""
    amount_paise = int(amount_rupees * 100)
    if settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET:
        client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
        rzp_order = client.order.create({
            'amount': amount_paise,
            'currency': 'INR',
            'receipt': f'bms_{uuid.uuid4().hex[:12]}',
            'payment_capture': 1,
        })
        return rzp_order['id']
    return f"order_test_{uuid.uuid4().hex[:14]}"


def get_recommended_movies(request, exclude_ids=None, limit=4):
    """Returns personalized movie recommendations from booking history & recently viewed movies."""
    exclude_ids = set(exclude_ids or [])
    recent_ids = request.session.get('recently_viewed_movies', [])

    preferred_genres = set()
    preferred_languages = set()

    if request.user.is_authenticated:
        booked_movies = Movie.objects.filter(booking__user=request.user).prefetch_related('genres', 'languages').distinct()
        for m in booked_movies:
            exclude_ids.add(m.id)
            preferred_genres.update(m.genres.values_list('id', flat=True))
            preferred_languages.update(m.languages.values_list('id', flat=True))

    if recent_ids:
        viewed_movies = Movie.objects.filter(id__in=recent_ids).prefetch_related('genres', 'languages')
        for m in viewed_movies:
            preferred_genres.update(m.genres.values_list('id', flat=True))
            preferred_languages.update(m.languages.values_list('id', flat=True))

    qs = Movie.objects.prefetch_related('genres', 'languages').annotate(
        booking_count=Count('booking', distinct=True)
    )

    if preferred_genres or preferred_languages:
        rec_qs = qs.filter(
            Q(genres__id__in=preferred_genres) | Q(languages__id__in=preferred_languages)
        ).exclude(id__in=exclude_ids).distinct().order_by('-rating', '-booking_count')
        results = list(rec_qs[:limit])
        if results:
            return results

    return list(qs.exclude(id__in=exclude_ids).order_by('-booking_count', '-rating')[:limit])


def movie_list(request):
    movies = (
        Movie.objects.all()
        .prefetch_related('genres', 'languages', 'theaters')
        .annotate(booking_count=Count('booking', distinct=True))
    )
    genres = Genre.objects.all().order_by('name')
    languages = Language.objects.all().order_by('name')
    cities = Theater.objects.values_list('city', flat=True).distinct().order_by('city')
    theater_names = Theater.objects.values_list('name', flat=True).distinct().order_by('name')

    search_query = request.GET.get('search', '').strip()
    selected_genre = request.GET.get('genre', '')
    selected_language = request.GET.get('language', '')
    selected_city = request.GET.get('city', '').strip()
    selected_theater = request.GET.get('theater', '').strip()
    selected_release = request.GET.get('release_date', '').strip()
    selected_rating = request.GET.get('rating', '').strip()
    selected_timing = request.GET.get('timing', '').strip()
    sort_by = request.GET.get('sort', 'popularity').strip()

    if search_query:
        movies = movies.filter(
            Q(name__icontains=search_query) | Q(cast__icontains=search_query)
        )
    if selected_genre:
        movies = movies.filter(genres__id=selected_genre)
    if selected_language:
        movies = movies.filter(languages__id=selected_language)
    if selected_city:
        movies = movies.filter(theaters__city__iexact=selected_city)
    if selected_theater:
        movies = movies.filter(theaters__name__iexact=selected_theater)
    if selected_release:
        movies = movies.filter(release_date__gte=selected_release)
    if selected_rating:
        try:
            movies = movies.filter(rating__gte=float(selected_rating))
        except ValueError:
            pass
    if selected_timing == 'morning':
        movies = movies.filter(theaters__time__hour__gte=6, theaters__time__hour__lt=12)
    elif selected_timing == 'afternoon':
        movies = movies.filter(theaters__time__hour__gte=12, theaters__time__hour__lt=17)
    elif selected_timing == 'evening':
        movies = movies.filter(theaters__time__hour__gte=17, theaters__time__hour__lt=21)
    elif selected_timing == 'night':
        movies = movies.filter(Q(theaters__time__hour__gte=21) | Q(theaters__time__hour__lt=6))

    movies = movies.distinct()

    sort_map = {
        'popularity': ('-booking_count', '-view_count', '-rating'),
        'newest': ('-release_date', '-id'),
        'rating': ('-rating', '-booking_count'),
        'price_low': ('ticket_price', '-rating'),
        'price_high': ('-ticket_price', '-rating'),
    }
    movies = movies.order_by(*sort_map.get(sort_by, ('-booking_count', '-rating')))

    total_matching = movies.count()
    paginator = Paginator(movies, 8)
    page_number = request.GET.get('page', 1)
    page_obj = paginator.get_page(page_number)

    recommended_movies = get_recommended_movies(request, limit=4)

    has_active_filters = any([
        search_query, selected_genre, selected_language, selected_city,
        selected_theater, selected_release, selected_rating, selected_timing
    ])

    return render(request, 'movies/movie_list.html', {
        'movies': page_obj,
        'page_obj': page_obj,
        'total_matching': total_matching,
        'genres': genres,
        'languages': languages,
        'cities': cities,
        'theater_names': theater_names,
        'search_query': search_query,
        'selected_genre': selected_genre,
        'selected_language': selected_language,
        'selected_city': selected_city,
        'selected_theater': selected_theater,
        'selected_release': selected_release,
        'selected_rating': selected_rating,
        'selected_timing': selected_timing,
        'sort_by': sort_by,
        'has_active_filters': has_active_filters,
        'recommended_movies': recommended_movies,
    })


def theater_list(request, movie_id):
    movie = get_object_or_404(
        Movie.objects.prefetch_related('genres', 'languages', 'extra_posters'),
        id=movie_id,
    )

    if request.method == 'POST':
        if not request.user.is_authenticated:
            messages.warning(request, "Please log in to rate or review this movie.")
            return redirect('login')

        rating_raw = request.POST.get('rating', '').strip()
        comment = request.POST.get('comment', '').strip()

        try:
            rating_val = int(rating_raw)
        except ValueError:
            rating_val = 0

        if rating_val < 1 or rating_val > 10 or not comment:
            messages.error(request, "Please select a rating (1–10) and enter your review comment.")
            return redirect('theater_list', movie_id=movie.id)

        is_verified = Booking.objects.filter(user=request.user, movie=movie).exists()

        Review.objects.update_or_create(
            movie=movie,
            user=request.user,
            defaults={
                'rating': rating_val,
                'comment': comment,
                'is_verified_viewer': is_verified,
            },
        )

        avg_rating = movie.reviews.aggregate(avg=Avg('rating'))['avg']
        if avg_rating is not None:
            movie.rating = round(avg_rating, 1)
            movie.save(update_fields=['rating'])

        messages.success(
            request,
            "Your review has been published" + (" with a Verified Viewer badge!" if is_verified else "!")
        )
        return redirect('theater_list', movie_id=movie.id)

    Movie.objects.filter(id=movie.id).update(view_count=movie.view_count + 1)
    recent = request.session.get('recently_viewed_movies', [])
    if movie.id in recent:
        recent.remove(movie.id)
    recent.insert(0, movie.id)
    request.session['recently_viewed_movies'] = recent[:10]

    theaters = Theater.objects.filter(movie=movie).order_by('time')
    reviews = movie.reviews.select_related('user').all()
    review_stats = reviews.aggregate(avg_rating=Avg('rating'), total_reviews=Count('id'))

    user_review = None
    user_has_booked = False
    if request.user.is_authenticated:
        user_review = reviews.filter(user=request.user).first()
        user_has_booked = Booking.objects.filter(user=request.user, movie=movie).exists()

    genre_ids = list(movie.genres.values_list('id', flat=True))
    lang_ids = list(movie.languages.values_list('id', flat=True))
    similar_movies = list(
        Movie.objects.filter(Q(genres__id__in=genre_ids) | Q(languages__id__in=lang_ids))
        .exclude(id=movie.id)
        .prefetch_related('genres', 'languages')
        .distinct()
        .order_by('-rating', '-view_count')[:4]
    )

    trending_movies = list(
        Movie.objects.exclude(id=movie.id)
        .prefetch_related('genres', 'languages')
        .annotate(booking_count=Count('booking', distinct=True))
        .order_by('-booking_count', '-view_count', '-rating')[:4]
    )

    return render(request, 'movies/theater_list.html', {
        'movie': movie,
        'theaters': theaters,
        'reviews': reviews,
        'review_stats': review_stats,
        'user_review': user_review,
        'user_has_booked': user_has_booked,
        'similar_movies': similar_movies,
        'trending_movies': trending_movies,
    })


@login_required
def book_seats(request, theater_id):
    release_expired_locks()
    theater = get_object_or_404(Theater, id=theater_id)
    seats = Seat.objects.filter(theater=theater).order_by('id')

    if request.method == 'POST':
        selected_seat_ids = request.POST.getlist('seats')
        if not selected_seat_ids:
            messages.error(request, "Please select at least one seat before proceeding.")
            return render(request, 'movies/seat_selection.html', {
                'theater': theater,
                'seats': seats,
                'preselected_ids': [],
            })

        with transaction.atomic():
            release_expired_locks()
            Seat.objects.filter(
                theater=theater, is_booked=False, locked_by=request.user
            ).update(locked_by=None, locked_until=None)

            chosen_seats = list(
                Seat.objects.select_for_update().filter(id__in=selected_seat_ids, theater=theater)
            )
            unavailable = [
                s.seat_number for s in chosen_seats
                if s.is_booked or s.is_locked_by_other(request.user)
            ]
            if unavailable:
                messages.error(
                    request,
                    f"Seat(s) {', '.join(unavailable)} were just booked or temporarily held by another user."
                )
                return redirect('book_seats', theater_id=theater.id)

            expires_at = timezone.now() + timedelta(minutes=2)
            for seat in chosen_seats:
                seat.locked_by = request.user
                seat.locked_until = expires_at
                seat.save(update_fields=['locked_by', 'locked_until'])

            Payment.objects.filter(
                user=request.user, theater=theater, status='PENDING'
            ).update(status='EXPIRED')

            total_amount = theater.price * len(chosen_seats)
            order_id = create_razorpay_order(total_amount)

            payment = Payment.objects.create(
                user=request.user,
                theater=theater,
                amount=total_amount,
                razorpay_order_id=order_id,
                status='PENDING',
                expires_at=expires_at,
            )
            payment.seats.set(chosen_seats)

        return redirect('checkout_payment', payment_id=payment.id)

    preselected_ids = []
    selected_param = request.GET.get('selected', '').strip()
    if selected_param:
        for raw_id in selected_param.split(','):
            if raw_id.strip().isdigit():
                preselected_ids.append(int(raw_id.strip()))
        if preselected_ids:
            Seat.objects.filter(
                theater=theater, is_booked=False, locked_by=request.user
            ).update(locked_by=None, locked_until=None)
            Payment.objects.filter(
                user=request.user, theater=theater, status='PENDING'
            ).update(status='EXPIRED')

    return render(request, 'movies/seat_selection.html', {
        'theater': theater,
        'seats': seats,
        'preselected_ids': preselected_ids,
    })


@login_required
def checkout_payment(request, payment_id):
    release_expired_locks()
    payment = get_object_or_404(Payment, id=payment_id, user=request.user)

    if payment.status == 'SUCCESS':
        return redirect('profile')

    if payment.is_expired or payment.status != 'PENDING':
        release_payment_seats(payment)
        messages.warning(
            request,
            "Your 2-minute seat reservation expired. You can retry payment from your Profile or pick new seats."
        )
        return redirect('profile')

    remaining_seconds = max(0, int((payment.expires_at - timezone.now()).total_seconds()))
    use_real_razorpay = bool(settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET)

    return render(request, 'movies/checkout.html', {
        'payment': payment,
        'seats': payment.seats.all(),
        'remaining_seconds': remaining_seconds,
        'razorpay_key_id': settings.RAZORPAY_KEY_ID,
        'amount_paise': int(payment.amount * 100),
        'use_real_razorpay': use_real_razorpay,
    })


@csrf_exempt
@login_required
def verify_payment(request, payment_id):
    payment = get_object_or_404(Payment, id=payment_id, user=request.user)

    if request.method != 'POST':
        return redirect('checkout_payment', payment_id=payment.id)

    if payment.status == 'SUCCESS':
        messages.info(request, "This payment was already confirmed. No duplicate booking was created.")
        return redirect('profile')

    if payment.is_expired or payment.status != 'PENDING':
        release_payment_seats(payment)
        messages.error(request, "Payment window expired before completion. Seats were released.")
        return redirect('profile')

    razorpay_payment_id = request.POST.get('razorpay_payment_id', '').strip()
    razorpay_order_id = request.POST.get('razorpay_order_id', payment.razorpay_order_id).strip()
    razorpay_signature = request.POST.get('razorpay_signature', '').strip()
    is_demo_checkout = request.POST.get('demo_checkout') == '1'

    if settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET and not is_demo_checkout:
        client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
        try:
            client.utility.verify_payment_signature({
                'razorpay_order_id': razorpay_order_id,
                'razorpay_payment_id': razorpay_payment_id,
                'razorpay_signature': razorpay_signature,
            })
        except razorpay.errors.SignatureVerificationError:
            payment.status = 'FAILED'
            payment.razorpay_payment_id = razorpay_payment_id or None
            payment.save(update_fields=['status', 'razorpay_payment_id'])
            release_payment_seats(payment)
            messages.error(request, "Payment signature verification failed. Seats have been released.")
            return redirect('profile')
    else:
        razorpay_payment_id = razorpay_payment_id or f"pay_test_{uuid.uuid4().hex[:14]}"
        razorpay_signature = "test_mode_verified"

    ok, status_msg, seat_numbers = finalize_payment_atomic(
        payment_id=payment.id,
        razorpay_payment_id=razorpay_payment_id,
        razorpay_signature=razorpay_signature,
    )
    if not ok:
        messages.error(request, status_msg)
        return redirect('book_seats', theater_id=payment.theater.id)

    messages.success(
        request,
        f"Payment successful! Seats {', '.join(seat_numbers)} confirmed. Your PDF E-Ticket is ready below."
    )
    return redirect('profile')


@login_required
def fail_payment(request, payment_id):
    """Records a failed transaction & releases seats."""
    payment = get_object_or_404(Payment, id=payment_id, user=request.user)
    if payment.status == 'SUCCESS':
        return redirect('profile')

    failed_rzp_id = (
        request.POST.get('razorpay_payment_id')
        or request.GET.get('razorpay_payment_id')
        or f"pay_failed_{uuid.uuid4().hex[:12]}"
    )
    payment.status = 'FAILED'
    payment.razorpay_payment_id = failed_rzp_id
    payment.save(update_fields=['status', 'razorpay_payment_id'])
    release_payment_seats(payment)

    messages.error(
        request,
        f"Payment failed for Order {payment.razorpay_order_id}. Reserved seats were released. You can retry anytime from your Profile."
    )
    return redirect('profile')


@login_required
def retry_payment(request, payment_id):
    """Creates a fresh Razorpay order & 2-minute lock for a FAILED/EXPIRED/CANCELLED payment if seats are free."""
    release_expired_locks()
    old_payment = get_object_or_404(Payment, id=payment_id, user=request.user)

    if old_payment.status == 'SUCCESS':
        messages.info(request, "This booking is already paid and confirmed.")
        return redirect('profile')

    if old_payment.status == 'PENDING' and not old_payment.is_expired:
        return redirect('checkout_payment', payment_id=old_payment.id)

    with transaction.atomic():
        release_expired_locks()
        seat_ids = list(old_payment.seats.values_list('id', flat=True))
        target_seats = list(
            Seat.objects.select_for_update().filter(id__in=seat_ids, theater=old_payment.theater)
        )
        if not target_seats:
            messages.error(request, "Original seats could not be found. Please choose seats again.")
            return redirect('book_seats', theater_id=old_payment.theater.id)

        unavailable = [
            s.seat_number for s in target_seats
            if s.is_booked or s.is_locked_by_other(request.user)
        ]
        if unavailable:
            messages.warning(
                request,
                f"Cannot retry original order: seat(s) {', '.join(unavailable)} are no longer available. Please pick new seats."
            )
            return redirect('book_seats', theater_id=old_payment.theater.id)

        expires_at = timezone.now() + timedelta(minutes=2)
        for seat in target_seats:
            seat.locked_by = request.user
            seat.locked_until = expires_at
            seat.save(update_fields=['locked_by', 'locked_until'])

        total_amount = old_payment.theater.price * len(target_seats)
        new_order_id = create_razorpay_order(total_amount)

        new_payment = Payment.objects.create(
            user=request.user,
            theater=old_payment.theater,
            amount=total_amount,
            razorpay_order_id=new_order_id,
            status='PENDING',
            expires_at=expires_at,
        )
        new_payment.seats.set(target_seats)

    messages.info(request, "New 2-minute payment session created for your seats.")
    return redirect('checkout_payment', payment_id=new_payment.id)


@login_required
def cancel_payment(request, payment_id):
    payment = get_object_or_404(Payment, id=payment_id, user=request.user)
    if payment.status == 'PENDING':
        payment.status = 'CANCELLED'
        payment.save(update_fields=['status'])
        release_payment_seats(payment)
    messages.info(request, "Payment cancelled and seats released.")
    return redirect('profile')


@csrf_exempt
def razorpay_webhook(request):
    """Server-side Razorpay Webhook Handler."""
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed'}, status=405)

    webhook_secret = getattr(settings, 'RAZORPAY_WEBHOOK_SECRET', '')
    received_signature = request.headers.get('X-Razorpay-Signature', '')
    raw_body = request.body

    if webhook_secret:
        expected_signature = hmac.new(
            webhook_secret.encode('utf-8'),
            raw_body,
            hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(expected_signature, received_signature):
            return JsonResponse({'error': 'Invalid webhook signature'}, status=400)

    try:
        payload = json.loads(raw_body.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'error': 'Invalid JSON payload'}, status=400)

    event = payload.get('event', '')
    payment_entity = payload.get('payload', {}).get('payment', {}).get('entity', {})
    order_entity = payload.get('payload', {}).get('order', {}).get('entity', {})

    order_id = payment_entity.get('order_id') or order_entity.get('id')
    rzp_payment_id = payment_entity.get('id', '')

    if not order_id:
        return JsonResponse({'status': 'ignored', 'reason': 'missing_order_id'})

    payment = Payment.objects.filter(razorpay_order_id=order_id).first()
    if not payment:
        return JsonResponse({'status': 'ignored', 'reason': 'order_not_found'})

    if event in ('payment.captured', 'order.paid'):
        ok, msg, _ = finalize_payment_atomic(
            payment_id=payment.id,
            razorpay_payment_id=rzp_payment_id or f"rzp_wh_{uuid.uuid4().hex[:10]}",
            razorpay_signature=received_signature or "webhook_verified",
        )
        return JsonResponse({'status': 'ok' if ok else 'failed', 'detail': msg})

    if event == 'payment.failed':
        if payment.status != 'SUCCESS':
            payment.status = 'FAILED'
            if rzp_payment_id:
                payment.razorpay_payment_id = rzp_payment_id
            payment.save(update_fields=['status', 'razorpay_payment_id'])
            release_payment_seats(payment)
        return JsonResponse({'status': 'failed_recorded'})

    return JsonResponse({'status': 'ignored', 'event': event})


@login_required
def download_ticket_pdf(request, booking_id):
    booking = get_object_or_404(
        Booking.objects.select_related('user', 'movie', 'theater', 'seat', 'payment'),
        id=booking_id,
        user=request.user,
    )
    if booking.payment:
        group_bookings = list(
            Booking.objects.select_related('user', 'movie', 'theater', 'seat', 'payment')
            .filter(payment=booking.payment, user=request.user)
            .order_by('seat__seat_number')
        )
    else:
        group_bookings = [booking]

    pdf_bytes = build_ticket_pdf_bytes(group_bookings)
    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="BookMySeat_Ticket_{booking.id}.pdf"'
    return response


def _parse_date_range(request):
    start_str = request.GET.get('start_date', '').strip()
    end_str = request.GET.get('end_date', '').strip()
    start_dt = None
    end_dt = None
    tz = timezone.get_current_timezone()

    if start_str:
        try:
            d = datetime.strptime(start_str, '%Y-%m-%d')
            start_dt = timezone.make_aware(datetime.combine(d.date(), datetime.min.time()), tz)
        except ValueError:
            start_str = ''
    if end_str:
        try:
            d = datetime.strptime(end_str, '%Y-%m-%d')
            end_dt = timezone.make_aware(datetime.combine(d.date(), datetime.max.time()), tz)
        except ValueError:
            end_str = ''
    return start_str, end_str, start_dt, end_dt


def build_admin_analytics(start_dt=None, end_dt=None):
    now = timezone.now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week_start = today_start - timedelta(days=7)
    month_start = today_start - timedelta(days=30)
    year_start = today_start - timedelta(days=365)

    bookings_qs = Booking.objects.all()
    payments_qs = Payment.objects.all()
    users_qs = User.objects.all()

    if start_dt:
        bookings_qs = bookings_qs.filter(booked_at__gte=start_dt)
        payments_qs = payments_qs.filter(created_at__gte=start_dt)
        users_qs = users_qs.filter(date_joined__gte=start_dt)
    if end_dt:
        bookings_qs = bookings_qs.filter(booked_at__lte=end_dt)
        payments_qs = payments_qs.filter(created_at__lte=end_dt)
        users_qs = users_qs.filter(date_joined__lte=end_dt)

    filtered_summary = bookings_qs.aggregate(
        total_revenue=Sum('amount_paid'),
        total_bookings=Count('id'),
    )
    period_revenue = Booking.objects.aggregate(
        daily=Sum('amount_paid', filter=Q(booked_at__gte=today_start)),
        weekly=Sum('amount_paid', filter=Q(booked_at__gte=week_start)),
        monthly=Sum('amount_paid', filter=Q(booked_at__gte=month_start)),
        yearly=Sum('amount_paid', filter=Q(booked_at__gte=year_start)),
    )

    daily_trends = list(
        bookings_qs.annotate(day=TruncDate('booked_at'))
        .values('day')
        .annotate(tickets=Count('id'), revenue=Sum('amount_paid'))
        .order_by('-day')[:14]
    )
    daily_trends.reverse()
    trend_labels = [row['day'].strftime('%d %b') for row in daily_trends if row['day']]
    trend_tickets = [row['tickets'] for row in daily_trends if row['day']]
    trend_revenues = [float(row['revenue'] or 0) for row in daily_trends if row['day']]

    monthly_revenue_qs = list(
        bookings_qs.annotate(month=TruncMonth('booked_at'))
        .values('month')
        .annotate(tickets=Count('id'), revenue=Sum('amount_paid'))
        .order_by('-month')[:6]
    )

    theater_filter = Q()
    if start_dt:
        theater_filter &= Q(booking__booked_at__gte=start_dt)
    if end_dt:
        theater_filter &= Q(booking__booked_at__lte=end_dt)

    busiest_theaters = list(
        Theater.objects.select_related('movie')
        .annotate(
            total_seats=Count('seats', distinct=True),
            booked_seats=Count('seats', filter=Q(seats__is_booked=True), distinct=True),
            booking_count=Count('booking', filter=theater_filter, distinct=True),
            revenue=Sum('booking__amount_paid', filter=theater_filter),
        )
        .order_by('-booking_count', 'name')
    )
    for t in busiest_theaters:
        t.occupancy_pct = round((t.booked_seats / t.total_seats) * 100, 1) if t.total_seats else 0.0

    movie_filter = Q()
    if start_dt:
        movie_filter &= Q(booking__booked_at__gte=start_dt)
    if end_dt:
        movie_filter &= Q(booking__booked_at__lte=end_dt)

    popular_movies = list(
        Movie.objects.annotate(
            booking_count=Count('booking', filter=movie_filter, distinct=True),
            revenue=Sum('booking__amount_paid', filter=movie_filter),
        )
        .order_by('-booking_count', 'name')
    )

    peak_hours_qs = list(
        bookings_qs.annotate(hour=ExtractHour('booked_at'))
        .values('hour')
        .annotate(bookings=Count('id'), revenue=Sum('amount_paid'))
        .order_by('-bookings')
    )
    peak_hour_label = (
        f"{peak_hours_qs[0]['hour']:02d}:00 - {peak_hours_qs[0]['hour']:02d}:59"
        if peak_hours_qs else "N/A"
    )
    hourly_map = {row['hour']: row['bookings'] for row in peak_hours_qs}
    hour_labels = [f"{h:02d}:00" for h in range(24)]
    hour_counts = [hourly_map.get(h, 0) for h in range(24)]

    payment_stats = payments_qs.aggregate(
        total_orders=Count('id'),
        success_count=Count('id', filter=Q(status='SUCCESS')),
        cancelled_count=Count('id', filter=Q(status='CANCELLED')),
        expired_count=Count('id', filter=Q(status='EXPIRED')),
        failed_count=Count('id', filter=Q(status='FAILED')),
        refunded_count=Count('id', filter=Q(status='REFUNDED')),
        refunded_amount=Sum('amount', filter=Q(status='REFUNDED')),
        lost_revenue=Sum('amount', filter=Q(status__in=['CANCELLED', 'EXPIRED', 'FAILED'])),
    )
    total_orders = payment_stats['total_orders'] or 0
    cancelled_total = (payment_stats['cancelled_count'] or 0) + (payment_stats['expired_count'] or 0)
    cancellation_rate = round((cancelled_total / total_orders) * 100, 1) if total_orders else 0.0

    total_users = users_qs.count()
    new_users_30d = User.objects.filter(date_joined__gte=month_start).count()
    user_growth_qs = list(
        users_qs.annotate(day=TruncDate('date_joined'))
        .values('day')
        .annotate(new_users=Count('id'))
        .order_by('-day')[:14]
    )
    user_growth_qs.reverse()
    user_growth_labels = [r['day'].strftime('%d %b') for r in user_growth_qs if r['day']]
    user_growth_counts = [r['new_users'] for r in user_growth_qs if r['day']]

    return {
        'total_revenue': filtered_summary['total_revenue'] or 0,
        'total_bookings': filtered_summary['total_bookings'] or 0,
        'daily_revenue': period_revenue['daily'] or 0,
        'weekly_revenue': period_revenue['weekly'] or 0,
        'monthly_revenue': period_revenue['monthly'] or 0,
        'yearly_revenue': period_revenue['yearly'] or 0,
        'total_movies': Movie.objects.count(),
        'total_theaters': Theater.objects.count(),
        'popular_movies': popular_movies,
        'busiest_theaters': busiest_theaters,
        'trend_labels': trend_labels,
        'trend_tickets': trend_tickets,
        'trend_revenues': trend_revenues,
        'monthly_revenue_rows': monthly_revenue_qs,
        'peak_hours': peak_hours_qs[:6],
        'peak_hour_label': peak_hour_label,
        'hour_labels': hour_labels,
        'hour_counts': hour_counts,
        'payment_stats': payment_stats,
        'cancelled_total': cancelled_total,
        'cancellation_rate': cancellation_rate,
        'total_users': total_users,
        'new_users_30d': new_users_30d,
        'user_growth_labels': user_growth_labels,
        'user_growth_counts': user_growth_counts,
        'movie_labels': [m.name for m in popular_movies[:6]],
        'movie_counts': [m.booking_count for m in popular_movies[:6]],
        'theater_labels': [f"{t.name} ({t.movie.name[:12]})" for t in busiest_theaters[:6]],
        'theater_revenues': [float(t.revenue or 0) for t in busiest_theaters[:6]],
    }


@user_passes_test(lambda u: u.is_staff)
def admin_dashboard(request):
    start_str, end_str, start_dt, end_dt = _parse_date_range(request)
    context = build_admin_analytics(start_dt=start_dt, end_dt=end_dt)
    context['start_date'] = start_str
    context['end_date'] = end_str
    return render(request, 'movies/admin_dashboard.html', context)


@user_passes_test(lambda u: u.is_staff)
def export_admin_csv(request):
    start_str, end_str, start_dt, end_dt = _parse_date_range(request)
    data = build_admin_analytics(start_dt=start_dt, end_dt=end_dt)

    response = HttpResponse(content_type='text/csv')
    filename = f"BookMySeat_Analytics_{start_str or 'all'}_to_{end_str or 'now'}.csv"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    writer = csv.writer(response)
    writer.writerow(['BookMySeat Business Analytics Report'])
    writer.writerow(['Date Range', start_str or 'All Time', 'to', end_str or 'Present'])
    writer.writerow([])

    writer.writerow(['KPI Summary', 'Value'])
    writer.writerow(['Filtered Total Revenue (INR)', data['total_revenue']])
    writer.writerow(['Filtered Total Tickets Sold', data['total_bookings']])
    writer.writerow(['Daily Revenue (Today)', data['daily_revenue']])
    writer.writerow(['Weekly Revenue (Last 7 Days)', data['weekly_revenue']])
    writer.writerow(['Monthly Revenue (Last 30 Days)', data['monthly_revenue']])
    writer.writerow(['Yearly Revenue (Last 365 Days)', data['yearly_revenue']])
    writer.writerow(['Peak Booking Hour', data['peak_hour_label']])
    writer.writerow(['Cancellation + Expiry Rate (%)', data['cancellation_rate']])
    writer.writerow(['Refunded Orders', data['payment_stats']['refunded_count'] or 0])
    writer.writerow(['Refunded Amount (INR)', data['payment_stats']['refunded_amount'] or 0])
    writer.writerow(['Total Registered Users', data['total_users']])
    writer.writerow([])

    writer.writerow(['Top Movies', 'Tickets Sold', 'Revenue (INR)'])
    for m in data['popular_movies']:
        writer.writerow([m.name, m.booking_count, m.revenue or 0])
    writer.writerow([])

    writer.writerow(['Theater', 'City', 'Movie', 'Booked Seats', 'Total Seats', 'Occupancy (%)', 'Revenue (INR)'])
    for t in data['busiest_theaters']:
        writer.writerow([t.name, t.city, t.movie.name, t.booked_seats, t.total_seats, t.occupancy_pct, t.revenue or 0])
    writer.writerow([])

    writer.writerow(['Peak Booking Hours', 'Bookings', 'Revenue (INR)'])
    for h in data['peak_hours']:
        writer.writerow([f"{h['hour']:02d}:00", h['bookings'], h['revenue'] or 0])

    return response