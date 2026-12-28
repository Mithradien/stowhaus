"""Förbehandling av kvittobilder före Tesseract. Bara Pillow, så att det går på en enkel server utan GPU.

Ingen hård tröskling av bilden som skickas vidare: det gör Tesseract själv, och bättre på en jämn gråbild.
"""
from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat

MAX_SIDE = 2500      # större än så läser inte Tesseract bättre, bara långsammare
UNEVEN = 40          # så mycket bakgrunden får skilja (0-255) innan skuggan jämnas ut
DARK = 150           # mörkare bakgrund än så räknas som ett mörkt foto
MAX_ANGLE = 8        # grader, för handhållna foton
SHARPEN = 150        # skärpa bara när kontrasten redan är så här stor, annars förstärks mest brus

def gray(image: Image.Image) -> Image.Image:
    """Gråskala. Genomskinliga ytor blir vita, inte svarta."""
    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
        rgba = image.convert("RGBA")
        image = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba)
    return image.convert("L")

def background(image: Image.Image) -> Image.Image:
    """Papprets ljushet utan texten, i åttondels storlek."""
    small = image.resize((max(1, image.width // 8), max(1, image.height // 8)), Image.Resampling.BOX)
    return small.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(3))

def even_light(image: Image.Image) -> Image.Image:
    """Tar bort skuggor och lyfter mörka foton. Jämnt ljusa bilder lämnas orörda."""
    paper = background(image)
    low, high = paper.getextrema()
    if high - low < UNEVEN and ImageStat.Stat(paper).mean[0] > DARK:
        return image
    paper = paper.resize(image.size, Image.Resampling.BILINEAR)
    return ImageChops.invert(ImageChops.subtract(paper, image))

def skew(image: Image.Image) -> float:
    """Hur många grader bilden ska vridas för att textraderna ska ligga vågrätt. 0 om det är osäkert."""
    small = image.copy()
    small.thumbnail((600, 600))
    ink = ImageOps.invert(ImageOps.autocontrast(small, 1)).point(lambda v: 255 if v > 128 else 0)

    def score(angle: float) -> float:
        # vågräta rader ger stor skillnad mellan textrader och mellanrum
        turned = ink.rotate(angle, Image.Resampling.BILINEAR)
        rows = turned.resize((1, turned.height), Image.Resampling.BOX)
        return ImageStat.Stat(rows).var[0]

    best = max(range(-MAX_ANGLE, MAX_ANGLE + 1), key=score)
    best = max((best + step / 4 for step in range(-3, 4)), key=score)
    flat = score(0)
    return best if abs(best) >= 0.5 and score(best) > flat * 1.1 else 0.0

def contrast(image: Image.Image) -> int:
    """Skillnaden mellan mörkt och ljust, utan den mörkaste och ljusaste procenten."""
    edge, seen, low = image.width * image.height // 100, 0, None
    for value, count in enumerate(image.histogram()):
        seen += count
        if low is None and seen > edge:
            low = value
        if seen >= image.width * image.height - edge:
            return value - low
    return 0

def prepare(image: Image.Image) -> Image.Image:
    """Gråskala, jämnt ljus, rätad, försiktig kontrast och skärpa. Ändrar inte originalet."""
    out = gray(image)
    out.thumbnail((MAX_SIDE, MAX_SIDE))
    if min(out.size) < 16:
        return out
    out = even_light(out)
    angle = skew(out)
    if angle:
        out = out.rotate(angle, Image.Resampling.BICUBIC, expand=True, fillcolor=255)
    sharpen = contrast(out) >= SHARPEN
    out = ImageOps.autocontrast(out, 1)
    return out.filter(ImageFilter.UnsharpMask(radius=1, percent=60, threshold=3)) if sharpen else out
