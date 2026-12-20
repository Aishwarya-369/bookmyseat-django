import re
from datetime import timedelta
from django.db import models
from django.contrib.auth.models import User
from django.core.validators import MinValueValidator, MaxValueValidator
from django.utils import timezone


class Genre(models.Model):
    name = models.CharField(max_length=100, unique=True)

    def __str__(self):
        return self.name


class Language(models.Model):
    name = models.CharField(max_length=100, unique=True)

    def __str__(self):
        return self.name


class Movie(models.Model):
    name = models.CharField(max_length=255, db_index=True)
    image = models.ImageField(upload_to="movies/", blank=True, null=True)
    poster_url = models.URLField(
        blank=True,
        null=True,
        help_text="Fallback external poster URL if no image is uploaded"
    )
    rating = models.DecimalField(max_digits=3, decimal_places=1, db_index=True)
    cast = models.TextField()
    description = models.TextField(blank=True, null=True)
    genres = models.ManyToManyField(Genre, blank=True, related_name='movies')
    languages = models.ManyToManyField(Language, blank=True, related_name='movies')
    trailer_url = models.URLField(
        blank=True,
        null=True,
        help_text="Paste any YouTube watch, share, or embed URL"
    )
    ticket_price = models.DecimalField(max_digits=7, decimal_places=2, default=250.00, db_index=True)
    release_date = models.DateField(default=timezone.now, db_index=True)
    view_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def display_poster(self):
        if self.image:
            return self.image.url
        if self.poster_url:
            return self.poster_url
        return "https://images.unsplash.com/photo-1489599849927-2ee91cede3ba?w=600&q=80"

    @property
    def gallery_posters(self):
        """Returns primary poster followed by any extra MoviePoster gallery URLs."""
        posters = [{'url': self.display_poster, 'caption': f"{self.name} — Official Poster"}]
        for p in self.extra_posters.all():
            if p.display_url:
                posters.append({'url': p.display_url, 'caption': p.caption or self.name})
        return posters

    def get_embed_trailer_url(self):
        """Converts standard YouTube watch/youtu.be/shorts URLs into embed URLs."""
        if not self.trailer_url:
            return ""
        patterns = [
            r'(?:youtube\.com\/watch\?v=|youtu\.be\/|youtube\.com\/embed\/|youtube\.com\/shorts\/)([A-Za-z0-9_-]{11})',
        ]
        for pattern in patterns:
            match = re.search(pattern, self.trailer_url)
            if match:
                return f"https://www.youtube.com/embed/{match.group(1)}?rel=0"
        return self.trailer_url

    def __str__(self):
        return self.name


class MoviePoster(models.Model):
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='extra_posters')
    image = models.ImageField(upload_to="movies/gallery/", blank=True, null=True)
    image_url = models.URLField(blank=True, null=True)
    caption = models.CharField(max_length=150, blank=True)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['display_order', 'id']

    @property
    def display_url(self):
        if self.image:
            return self.image.url
        return self.image_url or ""

    def __str__(self):
        return f"Poster for {self.movie.name} (#{self.id})"


class Review(models.Model):
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='reviews')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='movie_reviews')
    rating = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(10)],
        help_text="Rating from 1 to 10"
    )
    comment = models.TextField(max_length=1000)
    is_verified_viewer = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('movie', 'user')
        ordering = ['-is_verified_viewer', '-created_at']

    def __str__(self):
        return f"{self.user.username} — {self.movie.name} ({self.rating}/10)"


class Theater(models.Model):
    name = models.CharField(max_length=255)
    city = models.CharField(max_length=100, default="Chennai", db_index=True)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='theaters')
    time = models.DateTimeField(db_index=True)
    price = models.DecimalField(max_digits=7, decimal_places=2, default=250.00)

    def __str__(self):
        return f'{self.name} ({self.city}) - {self.movie.name} at {self.time}'


class Seat(models.Model):
    theater = models.ForeignKey(Theater, on_delete=models.CASCADE, related_name='seats')
    seat_number = models.CharField(max_length=10)
    is_booked = models.BooleanField(default=False, db_index=True)
    locked_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name='locked_seats'
    )
    locked_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=['theater', 'is_booked'], name='idx_seat_theater_booked'),
            models.Index(fields=['is_booked', 'locked_until'], name='idx_seat_lock_expiry'),
        ]

    @property
    def is_locked(self):
        if self.is_booked:
            return False
        if self.locked_until and self.locked_until > timezone.now():
            return True
        return False

    def is_locked_by_other(self, user):
        return self.is_locked and self.locked_by != user

    def lock_for_user(self, user, minutes=2):
        self.locked_by = user
        self.locked_until = timezone.now() + timedelta(minutes=minutes)
        self.save(update_fields=['locked_by', 'locked_until'])

    def release_lock(self):
        self.locked_by = None
        self.locked_until = None
        self.save(update_fields=['locked_by', 'locked_until'])

    def __str__(self):
        return f'{self.seat_number} in {self.theater.name}'


class Payment(models.Model):
    STATUS_CHOICES = [
        ('PENDING', 'Pending'),
        ('SUCCESS', 'Success'),
        ('FAILED', 'Failed'),
        ('EXPIRED', 'Expired'),
        ('CANCELLED', 'Cancelled'),
        ('REFUNDED', 'Refunded'),
    ]
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='payments')
    theater = models.ForeignKey(Theater, on_delete=models.CASCADE)
    seats = models.ManyToManyField(Seat, related_name='payments')
    amount = models.DecimalField(max_digits=9, decimal_places=2)
    razorpay_order_id = models.CharField(max_length=120, unique=True)
    razorpay_payment_id = models.CharField(max_length=120, blank=True, null=True)
    razorpay_signature = models.CharField(max_length=255, blank=True, null=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='PENDING', db_index=True)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=['status', 'created_at'], name='idx_payment_status_created'),
            models.Index(fields=['user', 'status'], name='idx_payment_user_status'),
        ]

    @property
    def is_expired(self):
        return timezone.now() > self.expires_at and self.status == 'PENDING'

    def __str__(self):
        return f'{self.razorpay_order_id} - {self.user.username} ({self.status})'


class Booking(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    seat = models.OneToOneField(Seat, on_delete=models.CASCADE)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE)
    theater = models.ForeignKey(Theater, on_delete=models.CASCADE)
    payment = models.ForeignKey(Payment, on_delete=models.SET_NULL, null=True, blank=True, related_name='bookings')
    amount_paid = models.DecimalField(max_digits=7, decimal_places=2, default=250.00)
    booked_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=['booked_at', 'movie'], name='idx_booking_date_movie'),
            models.Index(fields=['booked_at', 'theater'], name='idx_booking_date_theater'),
            models.Index(fields=['movie', 'theater'], name='idx_booking_movie_theater'),
        ]

    def __str__(self):
        return f'Booking by {self.user.username} for {self.seat.seat_number} at {self.theater.name}'