# Spec Delta

## Purpose

Mantiene la fuente única de verdad sobre el candidato (experiencia, logros, stack, preferencias, respuestas estándar y red de contactos), de la que se derivan todos los textos y formularios que produce el agente.

## ADDED Requirements

### Requirement: Perfil estructurado como única fuente de hechos
El sistema SHALL cargar los datos del candidato desde un perfil estructurado local (derivado del CV y del perfil de LinkedIn) y MUST rechazar la ejecución si el perfil falta o no pasa la validación de esquema.

#### Scenario: Perfil válido
- **WHEN** una corrida arranca y el perfil existe y es válido
- **THEN** el sistema lo carga y lo pone a disposición de las etapas de calificación, preparación y envío

#### Scenario: Perfil inválido o ausente
- **WHEN** una corrida arranca y el perfil falta o tiene campos obligatorios vacíos
- **THEN** el sistema aborta antes de recolectar avisos y reporta el error en el log y en el próximo digest

### Requirement: Respuestas estándar para formularios
El perfil SHALL incluir respuestas estándar reutilizables (ubicación, zona horaria, idiomas, modalidad, disponibilidad, links a LinkedIn, portfolio y proyectos) para completar formularios.

#### Scenario: Pregunta cubierta por una respuesta estándar
- **WHEN** un formulario pregunta por la zona horaria del candidato
- **THEN** el sistema responde con el valor de zona horaria del perfil (UTC-3)

### Requirement: Campos sensibles sin respuesta automática
El sistema MUST NOT responder automáticamente preguntas de pretensión salarial, declaraciones legales ni datos demográficos voluntarios, aunque el perfil contenga información relacionada. Las preguntas de autorización de trabajo o visa solo se responden según el requisito "Respuestas fijas de autorización de trabajo".

#### Scenario: Formulario con pregunta de autorización de trabajo
- **WHEN** un formulario pregunta si el candidato está autorizado a trabajar en EE. UU.
- **THEN** el sistema no responde esa pregunta y deriva la postulación a la cola manual

#### Scenario: Formulario con pregunta de pretensión salarial
- **WHEN** un formulario pregunta la pretensión salarial del candidato
- **THEN** el sistema no responde esa pregunta y deriva la postulación a la cola manual

### Requirement: Respuestas fijas de autorización de trabajo
El perfil SHALL permitir respuestas fijas de autorización de trabajo (autorizado en el país del rol, necesita sponsorship, estado migratorio). El sistema SHALL usarlas solo si el aviso es elegible para trabajo remoto desde Argentina, el rol está en Argentina, en una región que la incluye o en cualquier lugar, y la pregunta no nombra otro país; si no, MUST derivarla a la cola manual.

#### Scenario: Pregunta genérica en un rol remoto desde LATAM
- **WHEN** un aviso elegible ubicado en "Remote - LATAM" pregunta si el candidato está autorizado a trabajar en el país donde se ubica el rol
- **THEN** el sistema responde con la respuesta fija del perfil

#### Scenario: Pregunta que nombra otro país
- **WHEN** un aviso elegible pregunta si el candidato está autorizado a trabajar en Estados Unidos
- **THEN** el sistema no responde esa pregunta y deriva la postulación a la cola manual

#### Scenario: Rol ubicado en otro país
- **WHEN** un aviso ubicado en México pregunta si el candidato está autorizado a trabajar en el país del rol
- **THEN** el sistema no responde esa pregunta y deriva la postulación a la cola manual

#### Scenario: Respuesta fija vacía
- **WHEN** el perfil no tiene la respuesta fija que corresponde a la pregunta
- **THEN** el sistema no responde esa pregunta y deriva la postulación a la cola manual

### Requirement: Importación de conexiones de LinkedIn
El sistema SHALL importar el archivo de conexiones del export oficial de LinkedIn provisto manualmente por el candidato, y MUST NOT obtener datos de la cuenta de LinkedIn del candidato por scraping ni automatización del sitio. La búsqueda pública de avisos, sin cuenta, es una fuente de `job-discovery`.

#### Scenario: Export de conexiones disponible
- **WHEN** el candidato deja el archivo de conexiones en la carpeta de datos
- **THEN** el sistema importa nombre, empresa actual, cargo y fecha de conexión de cada contacto

#### Scenario: Sin export de conexiones
- **WHEN** no hay archivo de conexiones
- **THEN** el sistema funciona sin detección de referidos y lo indica en el digest

### Requirement: Privacidad de los datos del candidato
El sistema MUST guardar perfil, conexiones, base de datos, credenciales y capturas solo en la PC del candidato, fuera del control de versiones, y MUST NOT enviarlos a terceros salvo el contenido necesario para cada envío y las llamadas al LLM.

#### Scenario: Repositorio versionado
- **WHEN** se inspecciona el contenido versionado del proyecto
- **THEN** no contiene el perfil, el export de conexiones, la base de datos, tokens ni capturas
