# Changelog

## Consolidación local — 2026-12-01

- Creada la carpeta oficial independiente y recuperado el snapshot de publicación por contenido.
- Integrados Enterprise, Android, asistente, recomendaciones, comparación, cotizaciones, Resend y corrección HTTP 500.
- Recuperados correos HTML, confirmación al cliente, controles antiabuso y persistencia de solicitudes ante fallos SMTP.
- Conservados límites, roles, CSP, auditoría y cadena única de migraciones hasta 20261130_0008.
- Corregidos directorio de cargas APK ausente, TLS booleano SMTP, sesión tras login, redirecciones de Resend y reuso de idempotencia.
- Separadas las migraciones del arranque Render/Gunicorn y exigido TLS verificado para PostgreSQL remoto en producción.
- Incorporadas herramientas independientes de respaldo/restauración, con verificación completa y datos privados externos.
- Saneado el historial local para excluir SQLite históricos; originales preservados cifrados y mapa de commits verificable.
- Ejecutadas 124 pruebas, ensayo PostgreSQL, restauraciones y 20 vistas de navegador, más interacciones desktop/móvil.

No publicado. Sin push, despliegue, modificación de producción ni retirada de carpetas originales.
