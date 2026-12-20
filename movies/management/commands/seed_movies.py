from datetime import timedelta
from django.core.management.base import BaseCommand
from django.utils import timezone
from movies.models import Genre, Language, Movie, Theater, Seat


class Command(BaseCommand):
    help = "Seeds the database with movies, languages, genres, theaters, and seats."

    def handle(self, *args, **options):
        language_names = [
            "Tamil", "English", "Hindi", "Telugu",
            "Malayalam", "Kannada", "Japanese", "Korean"
        ]
        langs = {
            name: Language.objects.get_or_create(name=name)[0]
            for name in language_names
        }

        genre_names = [
            "Action", "Sci-Fi", "Thriller", "Drama",
            "Comedy", "Romance", "Animation", "Mystery"
        ]
        genres = {
            name: Genre.objects.get_or_create(name=name)[0]
            for name in genre_names
        }

        movies_data = [
            {
                "name": "Leo",
                "rating": 8.4,
                "cast": "Vijay, Trisha, Sanjay Dutt, Arjun Sarja",
                "description": "A mild-mannered cafe owner in Kashmir becomes a local hero, drawing unwanted attention from a ruthless cartel.",
                "trailer_url": "https://www.youtube.com/watch?v=Po3jStA673E",
                "poster_url": "https://images.unsplash.com/photo-1536440136628-849c177e76a1?w=600&q=80",
                "ticket_price": 250,
                "genres": ["Action", "Thriller"],
                "languages": ["Tamil", "Hindi", "Telugu", "Kannada"],
                "theater": ("PVR Palazzo IMAX, Vadapalani", 3),
            },
            {
                "name": "Interstellar",
                "rating": 9.2,
                "cast": "Matthew McConaughey, Anne Hathaway, Jessica Chastain",
                "description": "A team of explorers travel through a wormhole in space in an attempt to ensure humanity's survival.",
                "trailer_url": "https://www.youtube.com/watch?v=zSWdZVtXT7E",
                "poster_url": "https://images.unsplash.com/photo-1446776811953-b23d57bd21aa?w=600&q=80",
                "ticket_price": 320,
                "genres": ["Sci-Fi", "Drama"],
                "languages": ["English", "Hindi", "Tamil"],
                "theater": ("Sathyam Cinemas, Royapettah", 4),
            },
            {
                "name": "Vikram",
                "rating": 8.8,
                "cast": "Kamal Haasan, Vijay Sethupathi, Fahadh Faasil",
                "description": "A special investigator uncovers a masked vigilante syndicate while probing a string of high-profile murders.",
                "trailer_url": "https://www.youtube.com/watch?v=OKBMCL-frPU",
                "poster_url": "https://images.unsplash.com/photo-1509347528160-9a9e33742cdb?w=600&q=80",
                "ticket_price": 240,
                "genres": ["Action", "Mystery", "Thriller"],
                "languages": ["Tamil", "Telugu", "Malayalam", "Hindi"],
                "theater": ("AGS Cinemas, T. Nagar", 5),
            },
            {
                "name": "Manjummel Boys",
                "rating": 8.9,
                "cast": "Soubin Shahir, Sreenath Bhasi, Balu Varghese",
                "description": "A group of friends from Kochi faces a harrowing rescue mission when one of them falls into the Guna Caves.",
                "trailer_url": "https://www.youtube.com/watch?v=id848Ww1YLo",
                "poster_url": "https://images.unsplash.com/photo-1518709268805-4e9042af9f23?w=600&q=80",
                "ticket_price": 220,
                "genres": ["Thriller", "Drama"],
                "languages": ["Malayalam", "Tamil", "Telugu"],
                "theater": ("Escape Cinemas, Express Avenue", 6),
            },
            {
                "name": "Kalki 2898 AD",
                "rating": 8.3,
                "cast": "Prabhas, Amitabh Bachchan, Deepika Padukone, Kamal Haasan",
                "description": "In a dystopian future city, a bounty hunter crosses paths with a mysterious woman carrying the hope of a new era.",
                "trailer_url": "https://www.youtube.com/watch?v=kQDd1AhGIHk",
                "poster_url": "https://images.unsplash.com/photo-1534447677768-be436bb09401?w=600&q=80",
                "ticket_price": 300,
                "genres": ["Sci-Fi", "Action"],
                "languages": ["Telugu", "Tamil", "Hindi", "Kannada", "Malayalam", "English"],
                "theater": ("PVR Grand Galada, Pallavaram", 7),
            },
            {
                "name": "96",
                "rating": 9.1,
                "cast": "Vijay Sethupathi, Trisha Krishnan",
                "description": "Two high school sweethearts reunite after twenty-two years at a class reunion in Thanjavur.",
                "trailer_url": "https://www.youtube.com/watch?v=r0synl-lI4I",
                "poster_url": "https://images.unsplash.com/photo-1518676590629-3dcbd9c5a5c9?w=600&q=80",
                "ticket_price": 190,
                "genres": ["Romance", "Drama"],
                "languages": ["Tamil", "Telugu"],
                "theater": ("Kamala Cinemas, Vadapalani", 8),
            },
            {
                "name": "Suzume",
                "rating": 8.5,
                "cast": "Nanoka Hara, Hokuto Matsumura",
                "description": "A teenage girl teams up with a young man to close mystical doors unleashing disasters across Japan.",
                "trailer_url": "https://www.youtube.com/watch?v=5pTcio2hTSw",
                "poster_url": "https://images.unsplash.com/photo-1578632767115-351597cf2477?w=600&q=80",
                "ticket_price": 260,
                "genres": ["Animation", "Drama"],
                "languages": ["Japanese", "English", "Hindi"],
                "theater": ("INOX National, Virugambakkam", 9),
            },
            {
                "name": "Parasite",
                "rating": 9.0,
                "cast": "Song Kang-ho, Lee Sun-kyun, Cho Yeo-jeong",
                "description": "Greed and class discrimination threaten the newly formed symbiotic relationship between a wealthy family and a destitute clan.",
                "trailer_url": "https://www.youtube.com/watch?v=5xH0HfJHsaY",
                "poster_url": "https://images.unsplash.com/photo-1485846234645-a62644f84728?w=600&q=80",
                "ticket_price": 240,
                "genres": ["Thriller", "Comedy", "Drama"],
                "languages": ["Korean", "English"],
                "theater": ("Cinepolis, BSR Mall OMR", 10),
            },
        ]

        for item in movies_data:
            movie, _ = Movie.objects.update_or_create(
                name=item["name"],
                defaults={
                    "rating": item["rating"],
                    "cast": item["cast"],
                    "description": item["description"],
                    "trailer_url": item["trailer_url"],
                    "poster_url": item["poster_url"],
                    "ticket_price": item["ticket_price"],
                },
            )
            movie.genres.set([genres[g] for g in item["genres"]])
            movie.languages.set([langs[l] for l in item["languages"]])

            theater_name, hours_ahead = item["theater"]
            theater, _ = Theater.objects.get_or_create(
                name=theater_name,
                movie=movie,
                defaults={
                    "time": timezone.now() + timedelta(hours=hours_ahead),
                    "price": item["ticket_price"],
                },
            )

            for row in "ABC":
                for col in range(1, 7):
                    Seat.objects.get_or_create(
                        theater=theater,
                        seat_number=f"{row}{col}",
                    )

        self.stdout.write(
            self.style.SUCCESS(
                f"Seeded {Movie.objects.count()} movies and {Language.objects.count()} languages into Neon!"
            )
        )