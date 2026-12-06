"""Productor STOMP de pedidos para Craft & Beer.

Publica pedidos en la cola /queue/pedidos del broker (RabbitMQ con el plugin STOMP).
Las credenciales se leen del entorno, igual que en el resto de los servicios:
    $env:STOMP_USER = "demo"
    $env:STOMP_PASSWORD = "demo123"

Ejemplos:
    python productor_cerveceria.py --formato texto --mensaje "Retiro de pedidos desde las 18:00"
    python productor_cerveceria.py --formato fijo --id 123 --cliente nicolas --producto 2 --cantidad 3
    python productor_cerveceria.py --formato xml  --id 123 --cliente nicolas --producto 2 --cantidad 3
    python productor_cerveceria.py --formato json --id 123 --cliente nicolas --producto 2 --cantidad 3

Contrato del pedido (igual en fijo, xml y json):
    id        1 a 6 dígitos
    cliente   texto (en formato fijo, hasta 20 caracteres ASCII)
    producto  id del catálogo (1 a 6)
    cantidad  1 a 999
    monto     total en pesos chilenos (entero) = precio x cantidad
Formato fijo (41 caracteres): ID[6] CLIENTE[20] PRODUCTO[2] CANTIDAD[3] MONTO[10]
"""
import argparse
import json
import os
import sys
import xml.etree.ElementTree as ET

import stomp

DESTINO = "/queue/pedidos"
ANCHO_FIJO = 41  # 6 + 20 + 2 + 3 + 10

# Copia del inventario de backend_api.py: id -> (nombre, precio en CLP).
# Es temporal: cuando el backend publique los pedidos, el catálogo se leerá de allí.
CATALOGO = {
    1: ('"Hops & Glory" American IPA', 3500),
    2: ('"Nebulosa" Hazy IPA', 4200),
    3: ('"Doble Impacto" Double IPA', 4500),
    4: ('"Despertar" Coffee Porter', 3500),
    5: ('"Abismo" Imperial Stout', 4800),
    6: ('"Oasis" Blonde Ale', 2800),
}


def crear_pedido(identificador: str, cliente: str, producto: int, cantidad: int) -> dict:
    """Valida los datos y arma el pedido, calculando el monto con el catálogo."""
    if not (identificador.isascii() and identificador.isdigit() and len(identificador) <= 6):
        raise ValueError("--id debe tener entre 1 y 6 dígitos ASCII")
    if not cliente.strip():
        raise ValueError("--cliente no puede estar vacío")
    if producto not in CATALOGO:
        raise ValueError(f"--producto debe ser uno de: {sorted(CATALOGO)}")
    if not 1 <= cantidad <= 999:
        raise ValueError("--cantidad debe estar entre 1 y 999")
    _, precio = CATALOGO[producto]
    return {
        "id": identificador.zfill(6),
        "cliente": cliente.strip(),
        "producto": producto,
        "cantidad": cantidad,
        "monto": precio * cantidad,
    }


def construir_mensaje(formato: str, pedido: dict | None, texto: str) -> tuple[str, str]:
    if formato == "texto":
        return texto, "text/plain; charset=utf-8"
    if formato == "fijo":
        cliente = pedido["cliente"]
        if len(cliente) > 20 or not cliente.isascii():
            raise ValueError("En formato fijo, --cliente admite hasta 20 caracteres ASCII")
        registro = (
            f"{pedido['id']:0>6}"
            f"{cliente:<20}"
            f"{pedido['producto']:02d}"
            f"{pedido['cantidad']:03d}"
            f"{pedido['monto']:010d}"
        )
        if len(registro) != ANCHO_FIJO:
            raise ValueError(f"El registro fijo mide {len(registro)} caracteres y debe medir {ANCHO_FIJO}")
        return registro, "text/plain; charset=utf-8"
    if formato == "json":
        return json.dumps(pedido, ensure_ascii=False), "application/json; charset=utf-8"
    if formato == "xml":
        raiz = ET.Element("pedido")
        for clave, valor in pedido.items():
            ET.SubElement(raiz, clave).text = str(valor)
        return ET.tostring(raiz, encoding="unicode"), "application/xml; charset=utf-8"
    raise ValueError(f"Formato desconocido: {formato}")


def main():
    parser = argparse.ArgumentParser(description="Productor STOMP de pedidos - Craft & Beer")
    parser.add_argument("--formato", choices=["texto", "fijo", "xml", "json"], required=True)
    parser.add_argument("--mensaje", default="Hola desde el productor STOMP de Craft & Beer")
    parser.add_argument("--id", default="123", help="número de pedido (hasta 6 dígitos)")
    parser.add_argument("--cliente", default="nicolas")
    parser.add_argument(
        "--producto", type=int, default=1,
        help="id del catálogo: " + ", ".join(f"{k}={v[0]}" for k, v in CATALOGO.items()),
    )
    parser.add_argument("--cantidad", type=int, default=1)
    parser.add_argument("--host", default=os.getenv("STOMP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("STOMP_PORT", "61613")))
    args = parser.parse_args()

    pedido = None
    try:
        if args.formato != "texto":
            pedido = crear_pedido(args.id, args.cliente, args.producto, args.cantidad)
        cuerpo, mime = construir_mensaje(args.formato, pedido, args.mensaje)
    except ValueError as exc:
        parser.error(str(exc))

    usuario = os.getenv("STOMP_USER")
    clave = os.getenv("STOMP_PASSWORD")
    if not usuario or not clave:
        sys.exit("CRÍTICO: STOMP_USER y STOMP_PASSWORD no están configurados en el entorno.")

    # Enviar mensaje al broker
    conexion = stomp.Connection12([(args.host, args.port)], vhost="/")
    try:
        conexion.connect(usuario, clave, wait=True)
        conexion.send(
            destination=DESTINO,
            body=cuerpo,
            headers={
                "content-type": mime,
                "x-formato": args.formato,
                "persistent": "true",
            },
        )
        print(f"Mensaje enviado a {DESTINO} (formato={args.formato}):\n{cuerpo}")
    finally:
        if conexion.is_connected():
            conexion.disconnect()


if __name__ == "__main__":
    main()