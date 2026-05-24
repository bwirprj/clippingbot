# Clippingbot

Local-first AI assisted clipping workstation for turning long-form YouTube videos into reviewed, rendered 9:16 clips.

Clippingbot runs a FastAPI backend, Celery workers, Redis queues, yt-dlp downloads, ffmpeg rendering, optional MiniMax scoring, optional face-aware crops, and a Next.js dashboard for review and export.

## Features

- Submit a YouTube URL and extract candidate viral moments.
- Use MiniMax scoring when `MINIMAX_API_KEY` is configured, or local heuristic scoring when it is empty.
- Review, approve, reject, render, preview, and download clips from the dashboard.
- Render 9:16 MP4 clips with ASS/SRT captions.
- Use face-aware crop modes for single-speaker and two-speaker layouts.
- Keep work local with SQLite storage and automatic cleanup tasks.
- Optionally deliver rendered clips to Telegram.

## Requirements

- macOS or Linux
- Python 3.11+
- Node.js 20+
- Redis
- ffmpeg and ffprobe
- yt-dlp

On macOS with Homebrew:

```bash
brew install ffmpeg redis yt-dlp node
```

## Quick Start

Clone the repo:

```bash
git clone https://github.com/bwirprj/clippingbot.git
cd clippingbot
```

Create the Python environment:

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r backend/requirements-dev.txt
```

Install frontend dependencies:

```bash
cd frontend
npm install
cd ..
```

Create local configuration:

```bash
cp .env.example .env
```

For first-run testing, `MINIMAX_API_KEY` can stay empty. Clippingbot will use local heuristic scoring. Add a MiniMax API key when you want model-based clip analysis.

Start Redis:

```bash
redis-server
```

Start the backend API:

```bash
./scripts/start_backend.sh
```

Start the workers in separate terminals:

```bash
./scripts/start_worker_download.sh
./scripts/start_worker_analysis.sh
./scripts/start_worker_render.sh
./scripts/start_beat.sh
```

Start the dashboard:

```bash
./scripts/start_frontend.sh
```

Open:

```text
http://localhost:3000
```

## Configuration

Most settings are controlled through `.env`. Use `.env.example` as the source of truth for available options.

Important settings:

- `MINIMAX_API_KEY`: enables MiniMax-based analysis. Leave empty for heuristic scoring.
- `YTDLP_COOKIES_FROM_BROWSER`: browser name such as `chrome` when YouTube requires signed-in cookies.
- `YTDLP_COOKIE_FILE`: path to a Netscape cookies file as an alternative to browser cookies.
- `FACE_LAYOUT_MODE`: `off`, `motion_center`, or `auto_split`.
- `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`: optional Telegram delivery.
- `STORAGE_DIR`: local folder for raw media, temp renders, final clips, logs, and SQLite data.

## API Surface

- `GET /api/health`
- `POST /api/jobs`
- `GET /api/jobs`
- `GET /api/jobs/{id}`
- `GET /api/clips/{job_id}`
- `POST /api/clips/{clip_id}/approve`
- `POST /api/clips/{clip_id}/reject`
- `GET /api/export/{clip_id}`
- `GET /api/storage/usage`
- `GET /api/logs?limit=200`

## Development

Run backend tests:

```bash
source venv/bin/activate
PYTHONPATH=backend pytest backend/tests
```

Run frontend checks:

```bash
cd frontend
npm run typecheck
npm run build
```

Runtime output is intentionally ignored by git. The app creates `storage/` automatically on startup.

## Notes

- Rendering requires the raw downloaded media and subtitle files to still exist. If cleanup removes raw files, submit the URL again.
- `h264_videotoolbox` is the default encoder for Apple Silicon. If it is unavailable, rendering retries with `libx264`.
- YouTube may require cookies for some videos. Use `YTDLP_COOKIES_FROM_BROWSER` or `YTDLP_COOKIE_FILE` when that happens.
- Downloading and clipping videos can be subject to platform terms and copyright restrictions. Make sure you have the right to process and publish the source material.

## License

MIT
