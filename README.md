# AFCyber Solutions WEB

Carpeta oficial: `D:\PROYECTOS DE PROGRAMAS\AFCyber Solutions WEB`. Dominio: **afcybersolutions.com.do**.

Aplicación Flask y SQLAlchemy para la web corporativa, catálogo, asistente determinista gratuito, cotizaciones, administración, recursos y firma documental. PostgreSQL/Supabase son el destino previsto; Render es el hosting previsto. No se ha publicado esta consolidación.

El código local está integrado y las comprobaciones ejecutadas están documentadas en [INFORME_FINAL_DE_CALIDAD.md](INFORME_FINAL_DE_CALIDAD.md). No equivale a certificación productiva. Las cinco carpetas anteriores siguen intactas a la espera de validaciones externas y autorización final de retirada.

## Empezar

1. Leer [INSTALACION.md](INSTALACION.md) y activar un entorno virtual **fuera del repositorio**.
2. Usar exclusivamente SQLite local o el ensayo autorizado; no copiar credenciales productivas a desarrollo.
3. Configurar almacenamiento privado externo, claves propias y correo deshabilitado para pruebas.
4. Leer [BASE_DE_DATOS.md](BASE_DE_DATOS.md) antes de aplicar migraciones. El arranque del servidor no migra la base.

## Documentación operativa

- [ARQUITECTURA.md](ARQUITECTURA.md): módulos y límites.
- [CONFIGURACION_SUPABASE.md](CONFIGURACION_SUPABASE.md): alta segura del ensayo y pendientes remotos.
- [DESPLIEGUE_RENDER.md](DESPLIEGUE_RENDER.md): configuración futura y autorización requerida.
- [SEGURIDAD.md](SEGURIDAD.md): controles, correcciones y límites de la auditoría.
- [RESPALDO_Y_RESTAURACION.md](RESPALDO_Y_RESTAURACION.md): respaldo cifrado y recuperación.
- [HISTORIAL_DE_CONSOLIDACION.md](HISTORIAL_DE_CONSOLIDACION.md), [INVENTARIO_DE_ARCHIVOS.md](INVENTARIO_DE_ARCHIVOS.md) y [CHANGELOG.md](CHANGELOG.md): procedencia y cambios.

El historial Git original, índices, reflogs, objetos no referenciados y datos locales están en el respaldo privado cifrado. El historial operativo se saneó para excluir tres SQLite históricos; sus SHA cambian y existe un mapa de equivalencia. No restaurar referencias antiguas ni efectuar fetch indiscriminado sin revisar que no reintroduzcan esos objetos. El push está bloqueado localmente y exige autorización y una estrategia explícita respecto del historial de GitHub.

`docs/historico/` y los documentos marcados históricos conservan evidencia anterior, no instrucciones actuales de publicación. Los scripts antiguos de migración Neon/Render se archivaron allí y no son la ruta operativa autorizada.
