# Spec Delta

## Purpose

Decide qué oportunidades merecen esfuerzo: aplica filtros duros de elegibilidad y rol, asigna un segmento y calcula un puntaje de encaje con el perfil del candidato.

## ADDED Requirements

### Requirement: Filtro de elegibilidad geográfica
El sistema SHALL descartar oportunidades no elegibles para alguien que trabaja remoto desde Argentina, y SHALL aceptar las que admiten LATAM, Argentina, las Américas, cualquier lugar o una zona horaria compatible con UTC-3.

#### Scenario: Aviso restringido a EE. UU.
- **WHEN** un aviso indica "Remote (US only)" o exige autorización de trabajo en EE. UU.
- **THEN** el sistema lo descarta con el motivo "no elegible: ubicación"

#### Scenario: Región genérica del portal contradicha por el país o la descripción
- **WHEN** un portal marca el aviso como "Anywhere in the World" pero trae un país cargado o la descripción contiene una línea de ubicación como "Illinois, USA, Remote" o "United States - Remote", sin mencionar Argentina ni LATAM
- **THEN** el sistema usa ese país o esa línea, no la región genérica, y descarta el aviso con el motivo "no elegible: ubicación"

#### Scenario: Reglas mejoradas después de calificar
- **WHEN** un aviso calificado y todavía sin preparar quedaría descartado con las reglas vigentes
- **THEN** el sistema lo descarta antes de gastar en prepararlo

#### Scenario: Aviso abierto a LATAM
- **WHEN** un aviso indica "Remote - LATAM" o lista a Argentina entre los países permitidos
- **THEN** el sistema lo considera elegible

#### Scenario: Ubicación ambigua
- **WHEN** el texto de ubicación no permite decidir con reglas (p. ej. "Remote" sin más detalle)
- **THEN** el sistema clasifica la elegibilidad con el LLM usando la descripción completa y guarda la justificación

### Requirement: Filtro de rol y seniority
El sistema SHALL quedarse solo con roles de Solutions Engineer, Sales Engineer, Forward Deployed Engineer, Applied AI Engineer, Solutions Architect de IA, AI Deployment o Customer Engineer, de nivel senior o superior, full time o part time.

#### Scenario: Rol junior
- **WHEN** un aviso es "Junior Solutions Engineer"
- **THEN** el sistema lo descarta con el motivo "seniority"

#### Scenario: Rol relacionado con IA fuera de la lista
- **WHEN** un aviso es de un rol técnico de IA cara al cliente con otro título
- **THEN** el sistema lo deja pasar al scoring marcado como "rol adyacente"

### Requirement: Marcado de requisitos de título
El sistema SHALL marcar, sin descartarlas, las oportunidades que exigen título universitario completo.

#### Scenario: Aviso que exige título de grado
- **WHEN** un aviso exige un título universitario de 4 años
- **THEN** el sistema lo marca con "requiere título" y lo muestra así en el digest

### Requirement: Asignación de segmento
El sistema SHALL asignar a cada oportunidad elegible uno de los segmentos (1 AI agents para CX, 2 Voice AI, 3 automatización agéntica, 4 startups YC/seed, 5 part-time/contrato) o "otro", y usar ese orden como prioridad.

#### Scenario: Empresa de voice AI
- **WHEN** una oportunidad es de una empresa cuyo producto principal son agentes de voz
- **THEN** el sistema le asigna el segmento 2

### Requirement: Puntaje de encaje
El sistema SHALL calcular para cada oportunidad elegible un puntaje de 0 a 100 contra el perfil del candidato, con justificación y principales coincidencias y brechas.

#### Scenario: Oportunidad puntuada
- **WHEN** una oportunidad pasa los filtros duros
- **THEN** el sistema guarda su puntaje, su justificación y la fecha del cálculo

#### Scenario: Oportunidad por debajo del umbral
- **WHEN** el puntaje queda por debajo del umbral configurado
- **THEN** el sistema no prepara materiales para esa oportunidad y la lista solo en las métricas del digest
