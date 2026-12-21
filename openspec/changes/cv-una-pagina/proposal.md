# Proposal

## Why

Los CV que genera el agente no cumplen la guía de Silver.dev para conseguir entrevistas (https://docs.silver.dev/interview-ready/consiguiendo-entrevistas/preparando-el-cv): los 24 PDF generados hasta hoy tienen 2 páginas, usan una plantilla propia y abren con un resumen genérico. La guía marca la página única como motivo de rechazo, así que cada postulación nueva sale con una desventaja evitable.

## What Changes

- El CV SHALL ocupar exactamente una página. El generador lo comprueba sobre el PDF real, recorta lo menos relevante y, si aun así no entra, no lo envía y lo deriva a la cola manual con aviso.
- La primera sección del CV pasa a ser "Why <empresa> should hire me": 2 a 3 oraciones que conectan un hecho del perfil con algo que el aviso dice que la empresa busca o valora. Reemplaza al Summary y al titular debajo del nombre. **BREAKING** para el formato de los materiales de CV guardados.
- Los puestos consecutivos en una misma empresa se muestran como un solo bloque con la progresión de cargos (hoy Fortra ocupa cuatro bloques).
- Límites por CV: como máximo 2 proyectos y 3 certificaciones, elegidos según el aviso.
- El CV se compone con el template `silver-dev-cv` de Typst (https://typst.app/universe/package/silver-dev-cv), el que recomienda la guía, en lugar de la plantilla HTML propia. El orden de secciones pasa a ser el de su ejemplo: sección inicial, Experience, Skills, Projects, Education.
- El link a GitHub pasa a ser opcional desde el perfil.
- El juez suma controles de formato y redacción: texto inicial genérico, errores de ortografía y primera persona en los bullets.
- CV base (`data/profile.yaml`): se reescribe en tercera persona el bullet que hoy está en primera persona y se agrega la opción de GitHub.

Fuera de alcance: adaptar los títulos de puesto por empresa (quedan fijos, como exige el requisito vigente), comparar el CV contra LinkedIn, y un comando para generar un CV desde un aviso suelto.

## Capabilities

### New Capabilities

Ninguna.

### Modified Capabilities

- `application-preparation`: se agregan requisitos de formato y longitud del CV, de la sección inicial dirigida a la empresa y de los controles del juez sobre el CV. El requisito "CV adaptado por oportunidad" no cambia. Esta capacidad todavía no está archivada (la introduce el cambio `job-hunt-agent`), por eso el delta solo usa requisitos ADDED.

## Impact

- Código: `src/jobhunt/prepare/cv.py`, `src/jobhunt/prepare/judge.py`, `src/jobhunt/prepare/pipeline.py`, `src/jobhunt/templates/` (plantilla del CV), `src/jobhunt/profile.py`.
- Datos: `data/profile.yaml` (privado, sin versionar), `profile.example.yaml` y `tests/fixtures/profile.yaml`.
- Configuración: `pyproject.toml` (dependencia y archivos de plantilla empaquetados).
- Tests: `tests/test_prepare.py`, `tests/test_profile.py`, `tests/test_prompts.py`.
- Dependencia nueva: el paquete de Python `typst` (compilador incluido, con instaladores para Windows y macOS). El CV deja de renderizarse con Playwright, que sigue en uso para los formularios.
- Archivos nuevos dentro del proyecto: una copia del paquete `silver-dev-cv` 1.0.2 (licencia MIT) y la plantilla `.typ` del CV. Se elimina `cv.html.j2`.
- Los PDF ya generados en `data/cvs` no se regeneran; las reglas aplican a las postulaciones preparadas desde este cambio.
