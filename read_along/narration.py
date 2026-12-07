from .documents import markdown_text, render_text

MAX_SPOKEN_CODE_POINTS = 10_000
LIMIT_MESSAGE = f"Narration unavailable: spoken text exceeds {MAX_SPOKEN_CODE_POINTS:,} characters, including whitespace."


def spoken_text(source, text_format, *, rendered=None):
    if text_format != "markdown":
        return source
    # Match the article's text nodes, including whitespace between blocks.
    # Link destinations, HTML attributes and list markers are not text nodes.
    html = str(rendered if rendered is not None else render_text(source, text_format))
    return markdown_text(html)
