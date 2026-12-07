# Importador de pedidos · Equipo del proyecto

Rechazar cantidades negativas y medir después el coste de las importaciones grandes.

## Alcance y restricciones

Inspección en `121da27232696bc3e87c49781799047fbecb232a`. Integración en `main`.

Riesgo medio. Nivel de complejidad bajo. Coste previsto de 5 sobre 6 unidades relativas.

- api.py acepta cantidades negativas al validar un pedido.
- README.md exige que la carga de 10 000 filas se mida antes de optimizarla.
- Conservar la interfaz pública y trabajar sin servicios externos.

Herramientas disponibles · Git, Python

## Perfiles disponibles

### Backend (`backend`)

La función quantity de api.py acepta cantidades negativas.

- **Responsabilidad** · Modificar el servicio y comprobar sus contratos.
- **Entrega** · Corregir quantity y probar los valores -1, 0 y 3.
- **Activación** · Al cambiar una API o su lógica.
- **Fases** · Definición, Ejecución, Cierre
- **Competencias** · backend
- **Coste relativo** · 2

### Rendimiento (`performance`)

La guía exige medir una importación de 10 000 filas antes de optimizar.

- **Responsabilidad** · Medir la referencia y optimizar el cuello de botella.
- **Entrega** · Registrar el tiempo de la carga de referencia y compararlo tras la optimización.
- **Activación** · Al trabajar sobre esa métrica.
- **Fases** · Definición, Ejecución, Cierre
- **Competencias** · performance
- **Coste relativo** · 2

### Revisión técnica (`review`)

La entrega requiere una comprobación independiente. Contribuye al objetivo «Rechazar cantidades negativas y medir después el coste de las importaciones grandes». El riesgo es medio y el nivel de complejidad es bajo.

- **Responsabilidad** · Acordar criterios, verificar la versión exacta y comprobar su integración.
- **Entrega** · Criterios, dictamen con pruebas y evidencia de integración.
- **Activación** · Al definir, revisar o cerrar la mejora.
- **Fases** · Definición, Verificación, Cierre
- **Competencias** · review
- **Coste relativo** · 1

## Límites del piloto

Una mejora activa y una ejecución simultánea por proyecto.
Máximo de 16 ejecuciones por mejora, 3 ciclos y 3 intentos por turno. Cada turno dura hasta 45 minutos.

La composición se revisa entre tareas cuando cambia el alcance. El tablero muestra la tarea y el turno.
