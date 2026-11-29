# Reads the words in a picture with Windows' own text reader (built into Windows 10/11): on the laptop,
# free, no internet, about a tenth of a second. Used where a quick look is enough (the names WhatsApp's
# search shows), instead of sending a picture to an AI model (1-3 seconds and a free limit).
import asyncio

engine = None

def get_engine():
    global engine
    if engine is None:
        from winrt.windows.media.ocr import OcrEngine
        engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:  # (no reading language set for this user: any installed one)
            languages = OcrEngine.available_recognizer_languages
            engine = OcrEngine.try_create_from_language(languages[0]) if len(languages) else None
    return engine

async def read(picture):
    from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.storage.streams import DataWriter
    picture = picture.convert("RGBA")
    writer = DataWriter()
    writer.write_bytes(picture.tobytes("raw", "BGRA"))
    bitmap = SoftwareBitmap.create_copy_with_alpha_from_buffer(
        writer.detach_buffer(), BitmapPixelFormat.BGRA8, picture.width, picture.height, BitmapAlphaMode.PREMULTIPLIED)
    return await get_engine().recognize_async(bitmap)

def lines(picture, bigger=1.0):
    # [(words, left, top, right, bottom)] for every line of text in the picture, top to bottom.
    # None = this laptop can't read pictures (no reader installed): the caller falls back to the AI eyes.
    try:
        if get_engine() is None:
            return None
        if bigger != 1.0:  # small text is read better a bit larger
            picture = picture.resize((int(picture.width * bigger), int(picture.height * bigger)))
        result = asyncio.run(read(picture))
        found = []
        for line in result.lines:
            boxes = [w.bounding_rect for w in line.words]
            if not boxes:
                continue
            found.append((line.text.strip(),
                          min(b.x for b in boxes) / bigger, min(b.y for b in boxes) / bigger,
                          max(b.x + b.width for b in boxes) / bigger, max(b.y + b.height for b in boxes) / bigger))
        return sorted(found, key=lambda f: (f[2], f[1]))
    except Exception as e:
        print("(Windows' text reader failed:", str(e)[:100] + ")")
        return None
