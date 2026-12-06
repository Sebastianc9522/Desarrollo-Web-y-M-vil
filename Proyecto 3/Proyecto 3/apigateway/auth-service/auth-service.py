import hashlib
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import defaultdict, deque
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Header, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

logger = logging.getLogger("auth_service")

app = FastAPI(
    title="Craft & Beer - Authentication Service",
    description="Servicio de autenticación y emisión de tokens para el sistema Craft & Beer"
)

# CORS: solo los orígenes desde donde se sirve el frontend (el JS del navegador le habla
# directo a este servicio para login, registro y logout). Se cambian con FRONTEND_ORIGINS.
ORIGENES_POR_DEFECTO = (
    "http://127.0.0.1:5500,http://localhost:5500,http://127.0.0.1:8080,http://localhost:8080"
)
ORIGENES_FRONTEND = [
    origen.strip()
    for origen in os.getenv("FRONTEND_ORIGINS", ORIGENES_POR_DEFECTO).split(",")
    if origen.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=ORIGENES_FRONTEND,
    allow_credentials=False,  # la autenticación va en el header Bearer, no en cookies
    allow_methods=["POST"],
    allow_headers=["Authorization", "Content-Type"],
)

TOKEN_LIFETIME_MINUTES = 15
MAX_INTENTOS_FALLIDOS = 5      # intentos de login fallidos permitidos...
VENTANA_INTENTOS_SEG = 300     # ...dentro de esta ventana de tiempo (por IP y usuario)
MAX_REGISTROS_POR_HORA = 10    # cuentas que se pueden crear desde una misma IP...
VENTANA_REGISTRO_SEG = 3600    # ...en esta ventana de tiempo

# La base de datos queda junto a este archivo (o en AUTH_DB_PATH)
DB_PATH = os.getenv("AUTH_DB_PATH", str(Path(__file__).with_name("auth_service.db")))

# Este secreto DEBE coincidir con el 'auth_introspection_secret' de Vault
AUTH_INTROSPECTION_SECRET = os.getenv("AUTH_INTROSPECTION_SECRET")

if not AUTH_INTROSPECTION_SECRET:
    raise RuntimeError("CRÍTICO: AUTH_INTROSPECTION_SECRET no está configurado.")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ==============================================
# Base de datos (SQLite)
# ==============================================
@contextmanager
def bd():
    """Una conexión por operación. Autocommit: las transacciones se piden de forma explícita."""
    con = sqlite3.connect(DB_PATH, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        yield con
    finally:
        con.close()


def inicializar_bd():
    with bd() as con:
        con.executescript("""
            CREATE TABLE IF NOT EXISTS usuarios (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                email TEXT NOT NULL UNIQUE,
                nombre TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                roles TEXT NOT NULL,
                creado REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sesiones (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES usuarios(id),
                expira REAL NOT NULL
            );
        """)
        if con.execute("SELECT COUNT(*) FROM usuarios").fetchone()[0] == 0:
            clave = os.getenv("AUTH_ADMIN_PASSWORD")
            if not clave:
                clave = "password123"
                logger.warning(
                    "Usuario inicial 'nicolas' creado con la contraseña de demostración; "
                    "define AUTH_ADMIN_PASSWORD antes del primer arranque para cambiarla"
                )
            con.execute(
                "INSERT INTO usuarios (username, email, nombre, password_hash, roles, creado) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                ("nicolas", "nicolas@ejemplo.com", "Nicolas", hashear_password(clave), "cliente,admin", time.time())
            )


# ==============================================
# Contraseñas (scrypt, de la biblioteca estándar) y tokens
# ==============================================
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 14, 8, 1


def hashear_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    clave = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${clave.hex()}"


def verificar_password(password: str, almacenado: str) -> bool:
    try:
        _, n, r, p, salt_hex, clave_hex = almacenado.split("$")
        esperado = bytes.fromhex(clave_hex)
        calculado = hashlib.scrypt(
            password.encode("utf-8"), salt=bytes.fromhex(salt_hex),
            n=int(n), r=int(r), p=int(p), dklen=len(esperado)
        )
    except (ValueError, TypeError):
        return False
    return secrets.compare_digest(calculado, esperado)


# Se verifica contra este hash cuando el usuario no existe, para que responder
# "credenciales incorrectas" tarde lo mismo exista o no la cuenta.
HASH_FALSO = hashear_password(secrets.token_urlsafe(8))

inicializar_bd()  # crea las tablas y, la primera vez, el usuario inicial


def hash_token(token: str) -> str:
    """En la base de datos solo se guarda el hash del token, nunca el token."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# ==============================================
# Límites de intentos (login y registro)
# ==============================================
class LimitadorDeVentana:
    """Cuenta eventos por clave dentro de una ventana de tiempo y bloquea al superar el máximo."""

    def __init__(self, maximo: int, ventana_seg: int, mensaje: str):
        self.maximo = maximo
        self.ventana_seg = ventana_seg
        self.mensaje = mensaje
        self._eventos = defaultdict(deque)
        self._lock = threading.Lock()

    def verificar(self, clave):
        """Lanza 429 (con Retry-After) si la clave ya alcanzó el máximo dentro de la ventana."""
        ahora = time.monotonic()
        with self._lock:
            cola = self._eventos[clave]
            while cola and ahora - cola[0] > self.ventana_seg:
                cola.popleft()
            if not cola:
                self._eventos.pop(clave, None)
                return
            if len(cola) >= self.maximo:
                espera = int(self.ventana_seg - (ahora - cola[0])) + 1
                raise HTTPException(status_code=429, detail=self.mensaje, headers={"Retry-After": str(espera)})

    def registrar(self, clave):
        ahora = time.monotonic()
        with self._lock:
            if len(self._eventos) > 10_000:  # limpieza ocasional de claves que ya no se usan
                vencidas = [k for k, c in self._eventos.items() if not c or ahora - c[-1] > self.ventana_seg]
                for k in vencidas:
                    del self._eventos[k]
            self._eventos[clave].append(ahora)

    def limpiar(self, clave):
        with self._lock:
            self._eventos.pop(clave, None)


LIMITE_LOGIN = LimitadorDeVentana(
    MAX_INTENTOS_FALLIDOS, VENTANA_INTENTOS_SEG,
    "Demasiados intentos fallidos. Espera unos minutos antes de volver a intentar"
)
LIMITE_REGISTRO = LimitadorDeVentana(
    MAX_REGISTROS_POR_HORA, VENTANA_REGISTRO_SEG,
    "Demasiados intentos de registro desde tu red. Intenta nuevamente más tarde"
)


def ip_de(http: Request) -> str:
    return http.client.host if http.client else "desconocida"


# ==============================================
# Modelos
# ==============================================
class LoginRequest(BaseModel):
    # Acepta el nombre de usuario o el correo electrónico
    username: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=1, max_length=128)

class RegistroRequest(BaseModel):
    nombre: str = Field(min_length=2, max_length=60)
    email: str = Field(max_length=120)
    password: str = Field(min_length=8, max_length=128)

class IntrospectionRequest(BaseModel):
    token: str


# ==============================================
# Endpoints
# ==============================================
@app.post("/register", status_code=201)
def register(datos: RegistroRequest, http: Request):
    """Crea una cuenta de cliente. El rol admin nunca se asigna desde aquí."""
    ip = ip_de(http)
    LIMITE_REGISTRO.verificar(ip)
    LIMITE_REGISTRO.registrar(ip)  # cuenta cada intento, tenga éxito o no
    email = datos.email.strip().lower()
    nombre = datos.nombre.strip()
    if not EMAIL_RE.match(email):
        raise HTTPException(status_code=422, detail="Correo electrónico inválido")
    if len(nombre) < 2:
        raise HTTPException(status_code=422, detail="El nombre debe tener al menos 2 caracteres")

    try:
        with bd() as con:
            con.execute(
                "INSERT INTO usuarios (username, email, nombre, password_hash, roles, creado) "
                "VALUES (?, ?, ?, ?, 'cliente', ?)",
                (email, email, nombre, hashear_password(datos.password), time.time())
            )
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="Ya existe una cuenta con ese correo")
    return {"email": email, "nombre": nombre, "roles": ["cliente"]}


@app.post("/login")
def login(request: LoginRequest, http: Request):
    identificador = request.username.strip().lower()
    clave_intentos = (ip_de(http), identificador)
    LIMITE_LOGIN.verificar(clave_intentos)

    with bd() as con:
        user = con.execute(
            "SELECT * FROM usuarios WHERE username = ? OR email = ?", (identificador, identificador)
        ).fetchone()
        password_valida = verificar_password(request.password, user["password_hash"] if user else HASH_FALSO)
        if user is None or not password_valida:
            LIMITE_LOGIN.registrar(clave_intentos)
            raise HTTPException(status_code=401, detail="Credenciales incorrectas")
        LIMITE_LOGIN.limpiar(clave_intentos)

        access_token = secrets.token_urlsafe(32)
        ahora = time.time()
        con.execute("DELETE FROM sesiones WHERE expira < ?", (ahora,))  # limpia sesiones vencidas
        con.execute(
            "INSERT INTO sesiones (token_hash, user_id, expira) VALUES (?, ?, ?)",
            (hash_token(access_token), user["id"], ahora + TOKEN_LIFETIME_MINUTES * 60)
        )

    return {
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": TOKEN_LIFETIME_MINUTES * 60,
        "username": user["username"],
        "nombre": user["nombre"],
        "roles": user["roles"].split(",")
    }


@app.post("/logout", status_code=204)
def logout(authorization: str = Header(default="")):
    """Cierra la sesión del token enviado en 'Authorization: Bearer ...'. Es idempotente."""
    esquema, _, token = authorization.partition(" ")
    if esquema.lower() == "bearer" and token.strip():
        with bd() as con:
            con.execute("DELETE FROM sesiones WHERE token_hash = ?", (hash_token(token.strip()),))


@app.post("/introspect")
def introspect(request: IntrospectionRequest, x_gateway_auth_secret: str = Header(default="")):
    # Se comparan bytes: con texto, un header con caracteres no ASCII provocaría un error 500
    if not secrets.compare_digest(
        x_gateway_auth_secret.encode("utf-8"), AUTH_INTROSPECTION_SECRET.encode("utf-8")
    ):
        raise HTTPException(status_code=403, detail="Gateway no autorizado")

    token_hash = hash_token(request.token)
    with bd() as con:
        sesion = con.execute(
            "SELECT u.id, u.username, u.roles, s.expira FROM sesiones s "
            "JOIN usuarios u ON u.id = s.user_id WHERE s.token_hash = ?", (token_hash,)
        ).fetchone()
        if sesion is None:
            return {"active": False}
        if sesion["expira"] < time.time():
            con.execute("DELETE FROM sesiones WHERE token_hash = ?", (token_hash,))
            return {"active": False}

    return {
        "active": True,
        "user_id": f"C-{sesion['id']:03d}",
        "username": sesion["username"],
        "roles": sesion["roles"].split(","),
        "expires_at": datetime.fromtimestamp(sesion["expira"], timezone.utc).isoformat()
    }