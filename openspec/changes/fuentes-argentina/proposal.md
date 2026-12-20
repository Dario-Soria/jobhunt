# Proposal

## Why

En 18 días el agente juntó 8.228 avisos y ninguna postulación llegó a entrevista. El motivo principal está en la entrada: el registro de empresas se armó con startups de IA de EE. UU., y entre el 86 % y el 92 % de los avisos con título objetivo se descartan por ubicación. Las empresas que sí contratan en Argentina casi no están: de 127 que hoy publican vacantes remotas para Argentina, 7 están en el registro, y de 26 empresas con avisos de preventa en LinkedIn Argentina, 1.

Además las búsquedas por texto solo usan títulos del lado "constructor de IA" (solutions engineer, forward deployed, applied AI) y no los de preventa, implementación, servicios profesionales y automatización, que es donde el candidato tiene 13 años de trayectoria.

## What Changes

- **Títulos**: las listas de rol objetivo y adyacente y las búsquedas por texto cubren cuatro familias: preventa (A), posventa y entrega (B), constructor de IA (C) y automatización e integraciones (D), en inglés y en español.
- **Sin portugués**: un aviso con el título en portugués, o que exige portugués, se descarta por regla.
- **Registro orientado a Argentina**: se siembran en el registro las empresas cuyo portal público (Greenhouse, Lever o Ashby) tiene hoy avisos ubicados en Argentina o LATAM.
- **BREAKING — alta automática de empresas**: una empresa detectada en cualquier fuente entra sola al registro cuando su portal público tiene al menos un aviso ubicado en Argentina o LATAM. Deja de esperar la aprobación del candidato; el alta se informa en el resumen diario. Las que no cumplen esa condición se siguen proponiendo.
- **BREAKING — LinkedIn como fuente de avisos**: se agrega la búsqueda pública de empleos de LinkedIn, sin cuenta ni sesión del candidato, con un tope de consultas por corrida. Sigue prohibido todo lo que use la cuenta: navegar con sesión, mensajes, invitaciones y Easy Apply.
- **Presencial o híbrido solo en Buenos Aires**: la excepción que hoy tiene Indeed (CABA y provincia de Buenos Aires) pasa a ser una regla de elegibilidad para todas las fuentes: un aviso presencial o híbrido en otra provincia se descarta.

Queda fuera de este cambio: reducir la cola manual (seguir el link de postulación, respuestas por hechos, modo sombra) y permitir que el CV reescriba bullets. Van en cambios aparte.

## Capabilities

### New Capabilities

Ninguna.

### Modified Capabilities

`openspec/specs/` todavía está vacío: las capacidades viven en el cambio en curso `job-hunt-agent`. Este cambio agrega requisitos a dos de ellas y corrige el texto de los requisitos de `job-hunt-agent` que quedan contradichos.

- `job-discovery`: fuente LinkedIn pública, búsquedas por familia de títulos, alta automática de empresas que contratan en Argentina.
- `job-qualification`: familias de títulos A a D, descarte por portugués, presencial o híbrido solo en Buenos Aires.

Requisitos de `job-hunt-agent` cuyo texto se ajusta para no contradecir lo anterior: "Registro curado de empresas para ATS" (`job-discovery`), "Importación de conexiones de LinkedIn" (`candidate-profile`) y "LinkedIn fuera de la automatización" (`outreach-delivery`).

## Impact

- Código: `src/jobhunt/qualify/rules.py` y `scoring.py` (títulos, idioma, presencial), `src/jobhunt/sources/` (fuente nueva `linkedin.py`, registro de fuentes), `src/jobhunt/discovery.py` (alta automática), `companies.yaml` (siembra), `config.example.yaml` (búsquedas y opciones de LinkedIn), resumen diario.
- Configuración local: `config.yaml` del candidato define `search_queries` y `getonbrd_queries`, así que hay que ampliarlas ahí también.
- Dependencias: ninguna nueva. La fuente usa JobSpy, que ya está instalada y fijada en la versión 1.5.0 por la fuente Indeed.
- Riesgos: LinkedIn limita el ritmo de la búsqueda pública (en la prueba frenó después de unas 10 consultas seguidas) y esa búsqueda va contra sus condiciones de uso, aunque no involucra ninguna cuenta. Más avisos elegibles significan más gasto de LLM dentro del tope diario.
