Drop Ripster ticker-source HTML files or direct sheet images in this folder.

The Ripster alert service reads `.html`, `.htm`, and local image files whose filename contains the current market date. The source date rolls at premarket start, 4:00 AM Eastern by default, so a file dropped premarket becomes the source for that market day. Before 4:00 AM Eastern, the service keeps using the prior trading date.

Supported date formats are `YYYY-MM-DD` and `MM-DD-YYYY`, for example `ripster_2026-08-12.html` or `08-12-2026.html`.

If no current-date source file is present, or the current-date source has no visible tickers, it falls back to `RIPSTER_SYMBOLS` in `.env`.

If ticker symbols are visible text in the HTML, the service reads them directly. If the HTML only contains images, the service uses macOS Vision OCR on Ripster target sheets only: News Play and Day2/Day3 images. For direct local images, the service OCRs current-date image files such as `Pre Market planning 08-18-2026.png`.

The TradingView watchlist link is not used as a ticker source.
