# Rediseño de Dot Chat

El objetivo es poder seguir una conversación, inspeccionar el cambio al que se refiere y ver qué se ha comprobado sin perder el mensaje que se está escribiendo. La vista inicial combina una sala clara con un panel de código azul marino.

## Plan de ejecución

| Fase | Trabajo | Criterio de aceptación |
| --- | --- | --- |
| 1. Navegación | Trasladar el selector de proyectos y la rama a la cabecera. Agrupar salas, GitHub, equipo, actividad, cambios y conexiones en una barra lateral compacta. | Se pueden crear y vincular proyectos, cambiar de sala e identificar la rama y el proveedor activos. |
| 2. Conversación | Distinguir al propietario, al coordinador y a cada agente con avatares, roles y menciones. Reunir adjuntos, respuestas y destinatarios en el editor. | El chat permite enviar, responder, mencionar, adjuntar y consultar la evidencia. La actualización de un turno conserva el texto en curso. |
| 3. Seguimiento | Mostrar Plan, Código, Revisión y Entrega a partir del estado real. Mantener cerca las acciones de pausa, reanudación, decisión, duelo y cierre. | El usuario puede localizar el objetivo y la decisión pendiente sin buscar mensajes antiguos. |
| 4. Código y pruebas | Abrir los cambios de Git al lado de la sala. Vincular cada archivo, resultado de prueba y dictamen con su versión. Conservar la vista previa aislada, el historial y la comparación A/B. | Al cambiar de proyecto o versión desaparece la información anterior. Un estado sin resultados se distingue de una prueba superada. |
| 5. Personalización | Ajustar escala, letra de chat y código, avatares, ancho del chat y alto del panel de pruebas. Guardar preferencias locales y ofrecer restablecimiento. | El ratón y el teclado permiten ajustar los paneles. La escala inicial es del 90 %. Los tamaños sobreviven al reinicio aunque cambie el puerto local. |
| 6. Validación | Comprobar la interfaz con proyectos temporales y ejecutar las pruebas de interfaz, almacenamiento, Git y coordinación. | Probar una sala vacía y otra con actividad, pantallas anchas y estrechas, cambios de pestaña, ajustes y recuperación del estado. |

## Comportamiento de la pantalla

![Sala, diferencias entre versiones y panel de pruebas en un repositorio de demostración](docs/dot-chat-estudio.png)

- En escritorio, la conversación y el inspector comparten la ventana. Al plegar el inspector, el chat ocupa el ancho disponible. En una pantalla estrecha se abre una vista cada vez.
- La cabecera indica el proyecto, la rama y el proveedor de la sala. El selector de proyectos reúne la búsqueda, la creación local y la vinculación a GitHub.
- El panel **Cambios** consulta los archivos autorizados de la revisión. Los mensajes con un archivo y una versión permiten abrir esa referencia. Las pruebas se muestran con el nivel de detalle que registró el equipo.
- **Equipo** agrupa fichas, análisis y reparto de tareas. **Actividad** permite consultar los turnos, servicios, consumo y herramientas del proyecto. **Vista previa** mantiene las opciones de versión y ejecución disponibles.
- El menú **Apariencia** permite adaptar la escala y las medidas al monitor. Los temas claro, oscuro y Telegram siguen disponibles. Las preferencias de presentación son locales y comunes a las salas.

## Entrega

La aplicación de escritorio lee la interfaz desde los recursos de `dotchat/static` al iniciar el servidor. Para cargar una actualización se cierra la ventana de Dot Chat y se vuelve a abrir el acceso directo. Las comprobaciones de desarrollo usan un almacén temporal y un repositorio de prueba.
