from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from core.config import API_PREFIX
from routers import auth, artists, genres, preferences, songs, playlists, queue, events, chat

app = FastAPI()

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Change to specific origin in production: ["http://localhost:3000"]
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Range", "Accept-Ranges", "Content-Length"],
)

app.include_router(auth.router, prefix=API_PREFIX)
app.include_router(artists.router, prefix=API_PREFIX)
app.include_router(genres.router, prefix=API_PREFIX)
app.include_router(preferences.router, prefix=API_PREFIX)
app.include_router(songs.router, prefix=API_PREFIX)
app.include_router(playlists.router, prefix=API_PREFIX)
app.include_router(queue.router, prefix=API_PREFIX)
app.include_router(events.router, prefix=API_PREFIX)
app.include_router(chat.router, prefix=API_PREFIX)

@app.get("/")
async def root():
    return {"message": "Hello World"}
