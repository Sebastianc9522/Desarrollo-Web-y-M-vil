"""Consumidor STOMP de pedidos para Craft & Beer.

Escucha la cola /queue/pedidos, interpreta el mensaje según su formato
(texto, fijo, xml o json) y valida el contrato del pedido. Hay dos formas:
  - Pedido con varios productos (lo publica el backend, en json):
        {"id": "000123", "cliente": "nicolas", "items": [{"producto": 2, "cantidad": 3}], "monto": 12600}
  - Pedido de un solo producto (lo publica productor_cerveceria.py, en cualquier formato):
        id[6]  cliente[20]  producto[2]  cantidad[3]  monto[10]   (ancho fijo: 41 caracteres)
Internamente ambas quedan como un pedido con lista de ítems.
El backend ya descontó el stock al confirmar el pedido; el consumidor se encarga de procesarlo
(por ahora, preparar el despacho). Los mensajes válidos se confirman (ACK); los inválidos se
rechazan sin reencolar (NACK).
Si el broker se cae o se reinicia, el consumidor se reconecta solo (esperas de 1, 2, 4... hasta 30 segundos).

Credenciales por variables de entorno:
    $env:STOMP_USER = "demo"
    $env:STOMP_PASSWORD = "demo123"

Uso:
    python consumidor_cerveceria.py
"""
import argparse
import json
import os
import sys
import time
import xml.etree.ElementTree as ET

import stomp

DESTINO = "/queue/pedidos"

# Contrato de ancho fijo: debe coincidir con productor_cerveceria.py
CAMPOS_FIJOS = (("id", 6), ("cliente", 20), ("producto", 2), ("cantidad", 3), ("monto", 10))
ANCHO_FIJO = sum(ancho for _, ancho in CAMPOS_FIJOS)
MAX_ITEMS = 20


def entero_positivo(valor, campo: str) -> int:
    texto = str(valor)
    if not (texto.isascii() and texto.isdigit()):
        raise ValueError(f"El campo {campo} debe ser un entero positivo")
    return int(texto)


def normalizar_linea(datos) -> dict:
    """Valida un producto del pedido (producto + cantidad)."""
    if not isinstance(datos, dict):
        raise ValueError("Cada ítem del pedido debe ser un objeto con campos")
    faltantes = [c for c in ("producto", "cantidad") if datos.get(c) in (None, "")]
    if faltantes:
        raise ValueError(f"Faltan campos en el ítem: {', '.join(faltantes)}")
    linea = {
        "producto": entero_positivo(datos["producto"], "producto"),
        "cantidad": entero_positivo(datos["cantidad"], "cantidad"),
    }
    if not 1 <= linea["producto"] <= 99:
        raise ValueError("El producto debe estar entre 1 y 99")
    if not 1 <= linea["cantidad"] <= 999:
        raise ValueError("La cantidad debe estar entre 1 y 999")
    return linea


def normalizar_pedido(datos) -> dict:
    """Valida el contrato del pedido y lo deja con tipos uniformes (sea cual sea el formato)."""
    if not isinstance(datos, dict):
        raise ValueError("El pedido debe ser un objeto con campos")
    faltantes = [c for c in ("id", "cliente", "monto") if datos.get(c) in (None, "")]
    if faltantes:
        raise ValueError(f"Faltan campos del pedido: {', '.join(faltantes)}")

    identificador = str(datos["id"])
    if not (identificador.isascii() and identificador.isdigit() and len(identificador) <= 6):
        raise ValueError("El id debe tener entre 1 y 6 dígitos")
    cliente = str(datos["cliente"]).strip()
    if not cliente:
        raise ValueError("El cliente no puede estar vacío")
    monto = entero_positivo(datos["monto"], "monto")
    if monto < 1:
        raise ValueError("El monto debe ser mayor a 0")

    if "items" in datos:
        lineas = datos["items"]
        if not isinstance(lineas, list) or not 1 <= len(lineas) <= MAX_ITEMS:
            raise ValueError(f"items debe ser una lista de 1 a {MAX_ITEMS} productos")
        items = [normalizar_linea(linea) for linea in lineas]
        productos = [item["producto"] for item in items]
        if len(set(productos)) != len(productos):
            raise ValueError("Hay productos repetidos en el pedido")
    else:
        items = [normalizar_linea(datos)]  # pedido de un solo producto

    return {"id": identificador.zfill(6), "cliente": cliente, "items": items, "monto": monto}


def interpretar(cuerpo: str, headers: dict):
    formato = headers.get("x-formato", "").lower()
    tipo_mime = headers.get("content-type", "").lower()
    if not formato:
        if "application/json" in tipo_mime:
            formato = "json"
        elif "application/xml" in tipo_mime or "text/xml" in tipo_mime:
            formato = "xml"
        else:
            formato = "texto"
    if formato == "texto":
        return formato, cuerpo
    if formato == "fijo":
        if len(cuerpo) != ANCHO_FIJO:
            raise ValueError(f"Registro de ancho fijo inválido: {len(cuerpo)} caracteres, se esperan {ANCHO_FIJO}")
        datos = {}
        posicion = 0
        for campo, ancho in CAMPOS_FIJOS:
            datos[campo] = cuerpo[posicion:posicion + ancho]
            posicion += ancho
        return formato, normalizar_pedido(datos)
    if formato == "json":
        return formato, normalizar_pedido(json.loads(cuerpo))
    if formato == "xml":
        raiz = ET.fromstring(cuerpo)
        if raiz.tag != "pedido":
            raise ValueError("El nodo raíz de XML debe ser <pedido>")
        return formato, normalizar_pedido({elemento.tag: elemento.text for elemento in raiz})
    raise ValueError(f"Formato no soportado: {formato}")


def formatear_pesos(monto: int) -> str:
    return "$" + f"{monto:,}".replace(",", ".")


def procesar_pedido(pedido: dict):
    """Procesa un pedido válido. Por ahora prepara el despacho (imprime el detalle).

    El stock ya fue descontado por el backend al confirmar el pedido, así que aquí no se toca.
    """
    print(f"  Pedido {pedido['id']} | cliente: {pedido['cliente']} | total {formatear_pesos(pedido['monto'])}")
    for item in pedido["items"]:
        print(f"    - producto #{item['producto']} x{item['cantidad']}")


class Escuchador(stomp.ConnectionListener):
    def __init__(self, conexion):
        self.conexion = conexion

    def on_error(self, frame):
        print(f"ERROR del broker: {frame.body}")

    def on_disconnected(self):
        print("Conexión STOMP cerrada")

    def on_message(self, frame):
        ack_id = frame.headers["ack"]
        try:
            formato, contenido = interpretar(frame.body, frame.headers)
            print(f"\n[RECIBIDO] formato={formato}")
            if isinstance(contenido, str):
                print(contenido)
            else:
                procesar_pedido(contenido)
            self.conexion.ack(id=ack_id)
        except Exception as exc:
            print(f"[MENSAJE NO VÁLIDO] {exc}")
            self.conexion.nack(id=ack_id, requeue="false")


ESPERA_INICIAL = 1   # segundos antes del primer reintento; se duplica en cada fallo hasta el máximo
ESPERA_MAXIMA = 30


def conectar_y_suscribir(host, port, usuario, clave):
    """Abre la conexión STOMP y se suscribe a la cola de pedidos."""
    conexion = stomp.Connection12([(host, port)], vhost="/")
    conexion.set_listener("pedidos", Escuchador(conexion))
    conexion.connect(usuario, clave, wait=True)
    try:
        conexion.subscribe(
            destination=DESTINO, id="lector-pedidos",
            ack="client-individual", headers={"prefetch-count": "1"}
        )
    except Exception:
        if conexion.is_connected():
            conexion.disconnect()  # no dejar una conexión abierta sin suscripción
        raise
    return conexion


def escuchar_siempre(conectar, esperar=time.sleep, espera_inicial=ESPERA_INICIAL, espera_maxima=ESPERA_MAXIMA):
    """Mantiene el consumidor conectado. Si el broker no responde o la conexión se cae, reintenta
    con esperas crecientes; al lograr conectarse, la espera vuelve a empezar. Se detiene con Ctrl+C."""
    espera = espera_inicial
    conexion = None
    try:
        while True:
            try:
                conexion = conectar()
                print(f"Escuchando {DESTINO}. Presiona Ctrl+C para salir.")
                espera = espera_inicial
                while conexion.is_connected():
                    esperar(0.5)
                print("Se perdió la conexión con el broker.")
            except Exception as exc:
                print(f"No se pudo conectar al broker: {exc}")
            print(f"Reintentando en {espera} segundos...")
            esperar(espera)
            espera = min(espera * 2, espera_maxima)
    except KeyboardInterrupt:
        print("\nDeteniendo consumidor...")
    finally:
        if conexion is not None and conexion.is_connected():
            conexion.disconnect()


def main():
    parser = argparse.ArgumentParser(description="Consumidor STOMP de pedidos - Craft & Beer")
    parser.add_argument("--host", default=os.getenv("STOMP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("STOMP_PORT", "61613")))
    args = parser.parse_args()

    usuario = os.getenv("STOMP_USER")
    clave = os.getenv("STOMP_PASSWORD")
    if not usuario or not clave:
        sys.exit("CRÍTICO: STOMP_USER y STOMP_PASSWORD no están configurados en el entorno.")

    escuchar_siempre(lambda: conectar_y_suscribir(args.host, args.port, usuario, clave))


if __name__ == "__main__":
    main()