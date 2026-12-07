from html.parser import HTMLParser

from .documents import render_text

MAX_SPOKEN_CODE_POINTS = 10_000
LIMIT_MESSAGE = f"Narration unavailable: spoken text exceeds {MAX_SPOKEN_CODE_POINTS:,} characters, including whitespace."


class RenderedWords(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def spoken_text(source, text_format, *, rendered=None):
    if text_format != "markdown":
        return source
    # Match the article's text nodes, including whitespace between blocks.
    # Link destinations, HTML attributes and list markers are not text nodes.
    parser = RenderedWords()
    parser.feed(str(rendered if rendered is not None else render_text(source, text_format)))
    parser.close()
    return "".join(parser.parts)
