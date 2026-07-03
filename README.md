# ♟ Chess Trainer - AI Chess Analysis Platform

A full-stack chess analysis web app powered by Stockfish engine.

## Features
- Upload games via PGN or Lichess link
- Stockfish-powered move analysis (depth 14)
- Move classification: Brilliant, Great, Best, Excellent, Good, Book, Inaccuracy, Mistake, Blunder
- Interactive chessboard with move replay
- Evaluation bar (real-time)
- Square highlights and move badges
- Piece dragging with live eval updates
- Arrow drawing on board (right-click drag)
- Move and capture sounds
- White and black accuracy percentage
- User authentication with JWT

## Tech Stack
- **Backend:** Python FastAPI
- **Database:** SQLite
- **Chess Engine:** Stockfish
- **Frontend:** HTML, CSS, JavaScript
- **Libraries:** python-chess, chessboard.js, chess.js

## Setup

### 1. Install dependencies
pip install fastapi uvicorn sqlalchemy passlib python-jose python-chess requests

### 2. Download Stockfish
Download from https://stockfishchess.org/download/ and place stockfish.exe in the root folder

### 3. Run the server
uvicorn main:app --reload

### 4. Open the app
http://127.0.0.1:8000/frontend/index.html

## Project Structure
fastapi/
├── main.py
├── front_end/
│   ├── index.html
│   ├── dashboard.html
│   └── analysis.html
├── front_end_sounds/
├── stockfish.exe
└── chess_trainer.db