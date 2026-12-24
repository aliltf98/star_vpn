# context_processors.py
from main.models import SocialMedia, MainHeader, MainSectionLayout, MainFooter


def load_context(request):
    return {
        'SM': SocialMedia.objects.filter(status=True),
        'MainH': MainHeader.objects.filter(promote=True).first() or "",
        'MainF': MainFooter.objects.filter(promote=True).first() or "",
        'MainSL': MainSectionLayout.objects.all(),
    }