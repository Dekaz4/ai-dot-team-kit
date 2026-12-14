# Plan de desarrollo del piloto OpenCode

## Experiencia que debe ofrecer la sala

MASTER puede encargar un cambio desde Dot Chat o enviarlo por el canal de Dekaz. Paperclip asigna una sola mejora por proyecto. Cuando llega el turno de implementación, Dot Chat puede usar OpenCode con NVIDIA Build para preparar una propuesta sobre los archivos autorizados. Python valida su contenido, realiza las pruebas y publica la entrega en la rama de trabajo. El revisor del equipo evalúa el SHA entregado. Las condiciones de aprobación e integración de Paperclip siguen aplicándose.

## Entregas y aceptación

| Orden | Entrega | Cómo comprobarla |
|---|---|---|
| 1 | Separar reserva, ejecución, pruebas y publicación. Registrar el identificador de ejecución y la versión de partida antes de iniciar trabajo externo. | Pausar desde la interfaz mientras se calcula el cambio o se ejecutan las pruebas. Después de aceptar la pausa, las ramas y el número de entregas deben permanecer iguales. |
| 2 | Añadir un ejecutor sin interfaz, con un directorio de sesión privado, un plazo máximo, cancelación y salida acotada. Python le entrega el contenido autorizado del SHA asignado y recoge un cambio estructurado. | Simular saturación, respuesta incompleta y reinicio. Un reintento conserva el encargo y solo puede producir una entrega. Un turno revocado pierde el permiso de publicar. |
| 3 | Conservar el objetivo, los criterios, las decisiones de la sala y las observaciones del revisor. Vincular la sesión de OpenCode a la sala, al agente, a la tarea, al modelo y al contexto autorizado. | Retomar una corrección después de un rechazo. Cambiar de sala o de modelo y comprobar que la nueva ejecución recibe únicamente el contexto que le corresponde. |
| 4 | Configurar OpenCode por sala. Mostrar el destino y el alcance de los datos. Permitir modelo predeterminado y excepciones por agente. | Sin autorización, la ejecución con OpenCode queda bloqueada antes del envío a NVIDIA. El modelo elegido para implementar no altera el del revisor. |
| 5 | Verificar el recorrido desde los controles de Dot Chat hasta Git, con servicios simulados y repositorios temporales. | Registrar una única entrega, comprobar el dictamen independiente sobre el mismo SHA y verificar el cierre en la rama de destino del ensayo. Comprobar la pausa también desde la API que utiliza el botón. |

## Qué recordar y cuánto enviar

La memoria de sala recoge decisiones compartidas. Las notas privadas de un agente pertenecen a ese agente dentro de esa sala. La continuidad del encargo se apoya en el estado de Dot Chat y en Git. La sesión de OpenCode permite retomar un turno compatible. Si esa sesión falta, el contexto mínimo se reconstruye a partir del objetivo, la versión y los comentarios de revisión autorizados.

Una consulta breve de estado se responde con los datos locales. Cada intervención externa recibe el contexto que necesita. El implementador recibe los archivos concretos y el revisor recibe el diff y los resultados de las pruebas. Un modelo puede servir a varios perfiles. Cada perfil conserva su propia identidad y memoria. El consumo informado corresponde a la actividad registrada. Las cuotas y el precio efectivo dependen del servicio.

OpenCode prepara el cambio sin disponer de shell. Python ejecuta las comprobaciones en un directorio de trabajo temporal, con un entorno que excluye las claves de los proveedores. Si una prueba falla, el candidato queda sin publicar. Dot Chat guarda el identificador de la prueba y un diagnóstico breve para el siguiente intento del mismo implementador. El chat permite distinguir un fallo de pruebas de un rechazo del revisor, que solo recibe versiones entregadas.

## Activación y recuperación

Los ensayos del piloto se hacen con datos sintéticos. Para un repositorio vinculado, abre **Conexiones → OpenCode y Hermes en esta sala** y elige el modelo y los datos que pueden enviarse a NVIDIA Build. La clave se configura fuera del repositorio. En proyectos nuevos creados desde Studio puedes conceder permisos mediante la [preferencia de creación](studio.md#destino-y-autorización). Cada sala mantiene su propio permiso.

Antes de reanudar una ejecución interrumpida, Dot Chat debe contrastar el último turno con la rama de la tarea. Si la rama ya contiene la entrega, debe recuperar su recibo y continuar con la revisión de esa versión.

## Reproducir la aceptación

Desde la raíz del repositorio, ejecuta las pruebas del piloto con Python y Git instalados.

```console
python -B -m unittest discover -s tests -p "test_opencode*.py" -v
```

La prueba de sala introduce un fallo en `test_greeting_one_exclamation`, comprueba el diagnóstico del siguiente turno y sigue la corrección hasta su revisión e integración en un repositorio temporal. Los ensayos automáticos usan servicios simulados. Para comprobar un modelo real desde la sala, usa el control de prueba del modelo tras revisar qué datos envía.
