from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from sqlalchemy import create_engine, Column, Integer, String, DateTime
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from passlib.context import CryptContext
from jose import JWTError, jwt
from datetime import datetime, timedelta
from pydantic import BaseModel
from fastapi.staticfiles import StaticFiles
import os, chess, chess.pgn, chess.engine, io, json, math
import requests as http_requests
import re

# --- Config ---
SECRET_KEY = "changethislater123"
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 43200  # 30 days
# --- Database ---
DATABASE_URL = "sqlite:///./chess_trainer.db"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine)
Base = declarative_base()

# --- Models ---
class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True)
    email = Column(String, unique=True, index=True)
    password_hash = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)

class Game(Base):
    __tablename__ = "games"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer)
    pgn = Column(String)
    opening_name = Column(String, nullable=True)
    white_accuracy = Column(String, nullable=True)
    black_accuracy = Column(String, nullable=True)
    analysis_json = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

Base.metadata.create_all(bind=engine)

# --- Schemas ---
class RegisterRequest(BaseModel):
    username: str
    email: str
    password: str

class TokenResponse(BaseModel):
    access_token: str
    token_type: str

class UploadGameRequest(BaseModel):
    pgn: str

class AnalyzeRequest(BaseModel):
    game_id: int

class EvalRequest(BaseModel):
    fen: str

class ImportLinkRequest(BaseModel):
    url: str

# --- Helpers ---
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="login")

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def hash_password(password: str):
    return pwd_context.hash(password)

def verify_password(plain, hashed):
    return pwd_context.verify(plain, hashed)

def create_token(data: dict):
    to_encode = data.copy()
    to_encode["exp"] = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)):
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username = payload.get("sub")
        user = db.query(User).filter(User.username == username).first()
        if user is None:
            raise HTTPException(status_code=401, detail="Invalid token")
        return user
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid token")

# --- Fetch PGN from link ---
def fetch_pgn_from_link(url: str):
    try:
        if "chess.com" in url:
            match = re.search(r'/game/(?:live|daily)/(\d+)', url)
            if not match:
                return None, "Invalid Chess.com URL"
            game_id = match.group(1)
            api_res = http_requests.get(
                f"https://api.chess.com/pub/game/{game_id}",
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                }
            )
            if api_res.status_code != 200:
                return None, f"Chess.com API returned {api_res.status_code}. The game may be private."
            data = api_res.json()
            pgn = data.get("pgn")
            if not pgn:
                return None, "No PGN found in response"
            return pgn, None

        elif "lichess.org" in url:
            match = re.search(r'lichess\.org/([a-zA-Z0-9]+)', url)
            if not match:
                return None, "Invalid Lichess URL"
            game_id = match.group(1)
            res = http_requests.get(
                f"https://lichess.org/game/export/{game_id}?evals=0&clocks=0",
                headers={"Accept": "application/x-chess-pgn"}
            )
            if res.status_code != 200:
                return None, "Game not found on Lichess"
            return res.text, None

        else:
            return None, "Only Chess.com and Lichess links are supported"

    except Exception as e:
        return None, str(e)

# --- Stockfish Analysis Engine ---
def analyze_pgn(pgn_text: str):
    pgn = chess.pgn.read_game(io.StringIO(pgn_text))
    if pgn is None:
        return None

    PIECE_VALUES = {
        chess.PAWN: 1,
        chess.KNIGHT: 3,
        chess.BISHOP: 3,
        chess.ROOK: 5,
        chess.QUEEN: 9,
        chess.KING: 0
    }

    # Use deep depth limits to ensure engine evaluations are accurate
    engine = chess.engine.SimpleEngine.popen_uci("stockfish.exe")
    board = pgn.board()
    moves_analysis = []

    # Get baseline start evaluation
    info_before = engine.analyse(board, chess.engine.Limit(depth=14))
    cp_before = info_before["score"].white().score(mate_score=10000)
    best_move_before = info_before.get("pv", [None])[0]

    for move in pgn.mainline_moves():
        active_color = board.turn

        # --- Dynamic Chess.com Sacrifice Detection Heuristics ---
        moved_piece = board.piece_at(move.from_square)
        moved_piece_type = moved_piece.piece_type if moved_piece else None
        
        # Check if destination square is targeted by opponent defenders
        is_square_attacked = board.is_attacked_by(not active_color, move.to_square)
        
        captured_piece = board.piece_at(move.to_square)
        captured_value = PIECE_VALUES[captured_piece.piece_type] if captured_piece else 0
        moved_value = PIECE_VALUES[moved_piece_type] if moved_piece_type else 0

        # A move is classified as a physical hanging sacrifice if landing square value payload is lower than hanging piece value
        is_sacrifice = is_square_attacked and (captured_value < moved_value)

        # Commit move step 
        board.push(move)

        # Deep look-ahead analysis evaluation updates
        info_after = engine.analyse(board, chess.engine.Limit(depth=14))
        cp_after = info_after["score"].white().score(mate_score=10000)

        # Calculate centipawn metrics relative to the acting side player
        if active_color == chess.WHITE:
            cp_loss = cp_before - cp_after
        else:
            cp_loss = cp_after - cp_before

        player_cp_before = cp_before if active_color == chess.WHITE else -cp_before
        player_cp_after = cp_after if active_color == chess.WHITE else -cp_after

        # Sigmoid function for standardized mathematical win percentage loss curves 
        win_pct_before = 50 + 50 * (2 / (1 + math.exp(-0.00368208 * player_cp_before)) - 1)
        win_pct_after = 50 + 50 * (2 / (1 + math.exp(-0.00368208 * player_cp_after)) - 1)
        win_pct_loss = max(0.0, win_pct_before - win_pct_after)

        # Heuristic rules filter mapping logic for Theory / Book open phases
        is_book_move = False
        if len(moves_analysis) < 12 and cp_loss <= 20:
            is_book_move = True

        # --- Guardrails against "False Brilliant Bad Sacrifices" ---
        is_best_or_excellent = (move == best_move_before) or (cp_loss <= 15)
        is_completely_losing = (player_cp_after < -180)

        # --- Strict 9-Tier Evaluation Conditional Mapping ---
        if is_sacrifice and is_best_or_excellent and not is_completely_losing:
            move_type = "Brilliant"
        elif not is_sacrifice and cp_loss <= 5 and (player_cp_after - player_cp_before) > 150 and not is_completely_losing:
            move_type = "Great"
        elif move == best_move_before:
            move_type = "Best"
        elif is_book_move:
            move_type = "Book"
        elif cp_loss <= 15:
            move_type = "Excellent"
        elif cp_loss <= 35:
            move_type = "Good"
        elif cp_loss <= 85:
            move_type = "Inaccuracy"
        elif cp_loss <= 200:
            move_type = "Mistake"
        else:
            move_type = "Blunder"

        try:
            board.pop()
            best_san = board.san(best_move_before) if best_move_before else "?"
            board.push(move)
        except:
            best_san = str(best_move_before) if best_move_before else "?"

        moves_analysis.append({
            "move_number": len(moves_analysis) + 1,
            "played_move": move.uci(),
            "best_move": best_san,
            "evaluation": round(cp_after / 100.0, 2),
            "move_type": move_type,
            "win_pct_loss": win_pct_loss
        })

        # Slide values for next tracking cycle evaluation
        cp_before = cp_after
        best_move_before = info_after.get("pv", [None])[0]

    engine.quit()

    white_moves = [m for i, m in enumerate(moves_analysis) if i % 2 == 0]
    black_moves = [m for i, m in enumerate(moves_analysis) if i % 2 == 1]

    def calc_accuracy(move_list):
        if not move_list:
            return 0.0
        total_accuracy = 0
        for m in move_list:
            if m["move_type"] == "Book":
                move_acc = 100.0
            else:
                move_acc = 103.1668 * math.exp(-0.04354 * m["win_pct_loss"]) - 3.1669
            move_acc = max(0.0, min(100.0, move_acc))
            total_accuracy += move_acc
        return round(total_accuracy / len(move_list), 1)

    return {
        "moves": moves_analysis,
        "white_accuracy": calc_accuracy(white_moves),
        "black_accuracy": calc_accuracy(black_moves)
    }

# --- App Engine Core Routing ---
app = FastAPI(title="Chess Trainer API")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.mount("/frontend", StaticFiles(directory="front_end"), name="frontend")
app.mount("/sounds", StaticFiles(directory="front_end_sounds"), name="sounds")

@app.get("/")
def root():
    return {"message": "Chess Trainer API is running"}

@app.post("/register")
def register(data: RegisterRequest, db: Session = Depends(get_db)):
    if db.query(User).filter(User.username == data.username).first():
        raise HTTPException(status_code=400, detail="Username already taken")
    if db.query(User).filter(User.email == data.email).first():
        raise HTTPException(status_code=400, detail="Email already registered")
    user = User(username=data.username, email=data.email, password_hash=hash_password(data.password))
    db.add(user)
    db.commit()
    return {"message": "Account created successfully"}

@app.post("/login", response_model=TokenResponse)
def login(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == form.username).first()
    if not user or not verify_password(form.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid username or password")
    token = create_token({"sub": user.username})
    return {"access_token": token, "token_type": "bearer"}

@app.get("/profile")
def profile(current_user: User = Depends(get_current_user)):
    return {
        "id": current_user.id,
        "username": current_user.username,
        "email": current_user.email,
        "joined": current_user.created_at
    }

@app.post("/upload-game")
def upload_game(data: UploadGameRequest, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    game = Game(user_id=current_user.id, pgn=data.pgn)
    db.add(game)
    db.commit()
    db.refresh(game)
    return {"message": "Game uploaded", "game_id": game.id}

@app.get("/games")
def get_games(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    games = db.query(Game).filter(Game.user_id == current_user.id).all()
    return games

@app.post("/analyze")
def analyze(data: AnalyzeRequest, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    game = db.query(Game).filter(Game.id == data.game_id, Game.user_id == current_user.id).first()
    if not game:
        raise HTTPException(status_code=404, detail="Game not found")
    result = analyze_pgn(game.pgn)
    if not result:
        raise HTTPException(status_code=400, detail="Invalid PGN")
    game.white_accuracy = str(result["white_accuracy"])
    game.black_accuracy = str(result["black_accuracy"])
    game.analysis_json = json.dumps(result)
    db.commit()
    return result

@app.get("/analysis/{game_id}")
def get_analysis(game_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    game = db.query(Game).filter(Game.id == game_id, Game.user_id == current_user.id).first()
    if not game:
        raise HTTPException(status_code=404, detail="Game not found")
    if not game.analysis_json:
        raise HTTPException(status_code=404, detail="Not analyzed yet")
    return json.loads(game.analysis_json)

@app.post("/eval")
def eval_position(data: EvalRequest, current_user: User = Depends(get_current_user)):
    try:
        engine = chess.engine.SimpleEngine.popen_uci("stockfish.exe")
        board = chess.Board(data.fen)
        info = engine.analyse(board, chess.engine.Limit(depth=15))
        score = info["score"].white().score(mate_score=10000) / 100.0
        best_move = info.get("pv", [None])[0]
        best_san = board.san(best_move) if best_move else "?"
        engine.quit()
        return {
            "evaluation": round(score, 2),
            "best_move": best_san
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.post("/import-link")
def import_link(data: ImportLinkRequest, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    pgn, error = fetch_pgn_from_link(data.url)
    if error:
        raise HTTPException(status_code=400, detail=error)
    game = Game(user_id=current_user.id, pgn=pgn)
    db.add(game)
    db.commit()
    db.refresh(game)
    return {"message": "Game imported", "game_id": game.id}