from django.contrib import admin
from .models import Genre, Language, Movie, MoviePoster, Review, Theater, Seat, Payment, Booking


class MoviePosterInline(admin.TabularInline):
    model = MoviePoster
    extra = 1


@admin.register(Movie)
class MovieAdmin(admin.ModelAdmin):
    list_display = ('name', 'rating', 'ticket_price', 'release_date', 'view_count')
    search_fields = ('name', 'cast')
    list_filter = ('genres', 'languages', 'release_date')
    inlines = [MoviePosterInline]


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ('movie', 'user', 'rating', 'is_verified_viewer', 'created_at')
    list_filter = ('is_verified_viewer', 'rating', 'created_at')
    search_fields = ('movie__name', 'user__username', 'comment')


admin.site.register(Genre)
admin.site.register(Language)
admin.site.register(MoviePoster)
admin.site.register(Theater)
admin.site.register(Seat)
admin.site.register(Payment)
admin.site.register(Booking)