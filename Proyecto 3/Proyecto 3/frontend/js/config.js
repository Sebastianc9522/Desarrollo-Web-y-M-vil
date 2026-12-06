// ==============================================
// CONFIGURACIÓN DEL FRONTEND
// Direcciones de los servicios. Si cambias un puerto o un host, se cambia solo aquí.
// ==============================================
const CONFIG = {
    GATEWAY_URL: "http://127.0.0.1:8000/api",  // API Gateway (inventario y pedidos)
    AUTH_URL: "http://127.0.0.1:8100"          // Servicio de autenticación (login, registro y logout)
};

// ==============================================
// PRESENTACIÓN DE LOS PRODUCTOS
// El backend solo entrega datos (nombre, precio, categoría y stock). Cómo se ve cada producto
// se decide aquí: el color de la tarjeta según la categoría y la imagen según el id.
// ==============================================
const PRESENTACION = {
    claseTarjetaPorCategoria: {
        "IPA": "tarjeta-prod1",
        "Porter y Stout": "tarjeta-prod3",
        "Blonde Ale": "tarjeta-prod2"
    },
    claseTarjetaPorDefecto: "tarjeta-prod1",
    // Las imágenes están en la carpeta img/ y se llaman "Producto <id>.png"
    imagenProducto: (id) => `img/Producto ${id}.png`
};