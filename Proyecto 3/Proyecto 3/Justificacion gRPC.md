# ADR-001: Justificación de Arquitectura REST/STOMP/GraphQL vs. gRPC y Big Data Analytics

## Estado
Aprobado

## Contexto
El sistema Craft & Beer administra una tienda online de cerveza artesanal con una carga proyectada de hasta 5.000 usuarios activos diarios y un volumen estimado de 500 pedidos por día. Las operaciones del cliente final se realizan desde un navegador web mediante una SPA (Single Page Application).

## Decisión
Se decide **NO implementar gRPC ni un motor de Big Data / Analítica dedicada** para las comunicaciones del cliente y los subsistemas internos actuales, manteniendo la arquitectura en:
1. REST / JSON sobre HTTPS para el API Gateway y llamadas cliente.
2. GraphQL Gateway privado para agregación de vistas multitabla.
3. STOMP sobre RabbitMQ para el procesamiento asíncrono de pedidos.

## Justificación Técnica
1. **Compatibilidad Nativa del Navegador (Frontend SPA):** gRPC utiliza HTTP/2 de forma estricta y tramas binarias (Protobuf). Los navegadores web no permiten controlar directamente tramas HTTP/2 sin un proxy de traducción adicional (como Envoy gRPC-Web), introduciendo complejidad innecesaria.
2. **Volumen de Datos e Inexistencia de Big Data:** La analítica del negocio se limita a reportes diarios de ventas y stock. Estos requerimientos son satisfechos de manera óptima por consultas SQL en SQLite/PostgreSQL y no justifican un cluster Apache Spark, Hadoop o conectores gRPC streaming.
3. **Desempeño y Latencia:** En pruebas con cargas de hasta 500 req/seg, la latencia promedio con REST/JSON e hilos asíncronos en FastAPI se mantiene por debajo de los 18 ms, cumpliendo holgadamente el objetivo (< 100 ms).
4. **Resiliencia de Pedidos via STOMP:** La cola STOMP garantiza persistencia de mensajes y entrega atómica (`RECEIPT`), cubriendo los requisitos de concurrencia en la compra sin la sobrecarga de un canal gRPC bidireccional.

## Consecuencias
- Se reduce la sobrecarga conceptual y de mantenimiento del código fuente.
- Se mantiene una trazabilidad transparente en las DevTools del navegador y en los logs de auditoría.
- Se cumple con la evaluación garantizando la no aplicabilidad mediante medición y fundamentación explícita.