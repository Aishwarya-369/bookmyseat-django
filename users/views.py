from django.shortcuts import render, redirect
from django.contrib.auth import login, authenticate, update_session_auth_hash
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db.models import Q, Count
from .forms import UserRegisterForm, UserUpdateForm
from movies.models import Movie, Genre, Language, Theater, Booking, Payment
from movies.views import release_expired_locks, get_recommended_movies


def home(request):
    movies = Movie.objects.all().prefetch_related('genres', 'languages')
    genres = Genre.objects.all().order_by('name')
    languages = Language.objects.all().order_by('name')
    cities = Theater.objects.values_list('city', flat=True).distinct().order_by('city')
    theater_names = Theater.objects.values_list('name', flat=True).distinct().order_by('name')

    search_query = request.GET.get('search', '').strip()
    selected_city = request.GET.get('city', '').strip()
    selected_theater = request.GET.get('theater', '').strip()
    selected_genre = request.GET.get('genre', '').strip()
    selected_language = request.GET.get('language', '').strip()
    selected_rating = request.GET.get('rating', '').strip()
    selected_timing = request.GET.get('timing', '').strip()
    selected_release = request.GET.get('release_date', '').strip()
    sort_by = request.GET.get('sort', 'popularity').strip()

    movies = movies.annotate(booking_count=Count('booking', distinct=True))

    if search_query:
        movies = movies.filter(Q(name__icontains=search_query) | Q(cast__icontains=search_query))
    if selected_city:
        movies = movies.filter(theaters__city__iexact=selected_city)
    if selected_theater:
        movies = movies.filter(theaters__name__iexact=selected_theater)
    if selected_genre:
        movies = movies.filter(genres__id=selected_genre)
    if selected_language:
        movies = movies.filter(languages__id=selected_language)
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
    if selected_release:
        movies = movies.filter(release_date__gte=selected_release)

    movies = movies.distinct()

    sort_map = {
        'popularity': ('-booking_count', '-view_count', '-rating'),
        'newest': ('-release_date', '-id'),
        'rating': ('-rating', '-booking_count'),
        'price_low': ('ticket_price', '-rating'),
        'price_high': ('-ticket_price', '-rating'),
    }
    movies = movies.order_by(*sort_map.get(sort_by, ('-booking_count', '-rating')))

    has_active_filters = any([
        search_query, selected_city, selected_theater, selected_genre,
        selected_language, selected_rating, selected_timing, selected_release
    ])
    recommended_movies = get_recommended_movies(request, limit=4)

    return render(request, 'users/home.html', {
        'movies': movies[:8] if not has_active_filters else movies,
        'total_matching': movies.count(),
        'genres': genres,
        'languages': languages,
        'cities': cities,
        'theater_names': theater_names,
        'search_query': search_query,
        'selected_city': selected_city,
        'selected_theater': selected_theater,
        'selected_genre': selected_genre,
        'selected_language': selected_language,
        'selected_rating': selected_rating,
        'selected_timing': selected_timing,
        'selected_release': selected_release,
        'sort_by': sort_by,
        'has_active_filters': has_active_filters,
        'recommended_movies': recommended_movies,
    })


def register(request):
    if request.method == 'POST':
        form = UserRegisterForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            messages.success(request, f"Welcome to BookMySeat, {user.username}!")
            return redirect('home')
    else:
        form = UserRegisterForm()
    return render(request, 'users/register.html', {'form': form})


def login_view(request):
    if request.method == 'POST':
        form = AuthenticationForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            messages.success(request, f"Welcome back, {user.username}!")
            next_url = request.GET.get('next')
            return redirect(next_url if next_url else 'home')
    else:
        form = AuthenticationForm()
    return render(request, 'users/login.html', {'form': form})


@login_required
def profile(request):
    release_expired_locks()
    if request.method == 'POST':
        u_form = UserUpdateForm(request.POST, instance=request.user)
        if u_form.is_valid():
            u_form.save()
            messages.success(request, "Your profile has been updated!")
            return redirect('profile')
    else:
        u_form = UserUpdateForm(instance=request.user)

    bookings = (
        Booking.objects.filter(user=request.user)
        .select_related('movie', 'theater', 'seat', 'payment')
        .order_by('-booked_at')
    )
    payments = (
        Payment.objects.filter(user=request.user)
        .select_related('theater', 'theater__movie')
        .prefetch_related('seats')
        .order_by('-created_at')
    )
    return render(request, 'users/profile.html', {
        'u_form': u_form,
        'bookings': bookings,
        'payments': payments,
    })


@login_required
def reset_password(request):
    if request.method == 'POST':
        form = PasswordChangeForm(request.user, request.POST)
        if form.is_valid():
            user = form.save()
            update_session_auth_hash(request, user)
            messages.success(request, "Your password was successfully updated!")
            return redirect('profile')
    else:
        form = PasswordChangeForm(request.user)
    return render(request, 'users/reset_password.html', {'form': form})