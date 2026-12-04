"""Link-preview metadata for the public Studio pages.

A composition or starting point is shared as a link (#186, #197). Chat apps and social sites read the
page head for a title, a description and an image; this module writes those tags once, so the Studio
page (``watch.html``) and the front door (``index.html``) say the same thing.

The description is README.md's own one-line description, word for word (a test holds them equal); nothing
else is claimed. The image is ``share-preview.png``, which the Pages build draws from the public demo
library (``tools.publishing.launch_files``). Link previews need absolute URLs, so the tags name the public
site address.
"""
from __future__ import annotations

from html import escape

PUBLIC_SITE_URL = 'https://loop-compositor-studio.pages.dev/'
# README.md's own description, verbatim: the welcome line and every preview description.
WELCOME_LINE = 'Reusable software for independently clocked simultaneous audiovisual compositions.'
SHARE_TITLE = 'SIMVLTANEA studio: loops on their own clocks'
SHARE_PREVIEW_FILE = 'share-preview.png'
SHARE_PREVIEW_SIZE = (1200, 630)
SHARE_PREVIEW_ALT = 'Four panels side by side, coloured from the public demo library.'

FEED_FILE = 'feed.xml'
SITEMAP_FILE = 'sitemap.xml'


def feed_links() -> str:
    """The ``<head>`` links to the Atom feed and the sitemap the Pages build writes (``tools.publishing.site_feeds``)."""
    return (f'<link rel="alternate" type="application/atom+xml" title="SIMVLTANEA versions and process" href="{FEED_FILE}">'
            f'<link rel="sitemap" type="application/xml" href="{SITEMAP_FILE}">')


def share_tags(path: str = '', title: str = SHARE_TITLE, description: str = WELCOME_LINE,
               image: str = SHARE_PREVIEW_FILE, alt: str = SHARE_PREVIEW_ALT) -> tuple[tuple[str, str, str], ...]:
    """The (attribute, name, content) of every description, Open Graph and Twitter card tag for one page."""
    if path.startswith('/') or '://' in path:
        raise ValueError('share_meta takes a path relative to the public site root')
    if image.startswith('/') or '://' in image:
        raise ValueError('share_meta takes an image path relative to the public site root')
    width, height = SHARE_PREVIEW_SIZE
    image_url = PUBLIC_SITE_URL + image
    return (
        ('name', 'description', description),
        ('property', 'og:type', 'website'),
        ('property', 'og:site_name', 'SIMVLTANEA'),
        ('property', 'og:title', title),
        ('property', 'og:description', description),
        ('property', 'og:url', PUBLIC_SITE_URL + path),
        ('property', 'og:image', image_url),
        ('property', 'og:image:type', 'image/png'),
        ('property', 'og:image:width', str(width)),
        ('property', 'og:image:height', str(height)),
        ('property', 'og:image:alt', alt),
        ('name', 'twitter:card', 'summary_large_image'),
        ('name', 'twitter:title', title),
        ('name', 'twitter:description', description),
        ('name', 'twitter:image', image_url),
        ('name', 'twitter:image:alt', alt),
    )


def meta_html(tags: tuple[tuple[str, str, str], ...]) -> str:
    return '\n'.join(f'<meta {kind}="{name}" content="{escape(value, quote=True)}">' for kind, name, value in tags)


def share_meta(path: str = '') -> str:
    """Return the description, Open Graph and Twitter card tags for the page at ``path`` on the site."""
    return meta_html(share_tags(path))


def page_meta(path: str, title: str, description: str, image: str, alt: str) -> str:
    """The canonical link and every preview tag of a public page that writes its own head (the Iterations catalog).

    ``image`` is the card ``tools.publishing.page_previews`` draws for the page at build time."""
    return (f'<link rel="canonical" href="{escape(PUBLIC_SITE_URL + path, quote=True)}">'
            + meta_html(share_tags(path, title=title, description=description, image=image, alt=alt)))
