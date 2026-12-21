# Spec Delta

## Purpose

Genera los materiales de cada oportunidad calificada (CV adaptado, respuestas de formulario, email y borradores para LinkedIn) y los somete a una revisión automática de calidad y veracidad antes de cualquier envío.

## ADDED Requirements

### Requirement: CV adaptado por oportunidad
El sistema SHALL generar un CV en PDF por oportunidad que selecciona y reordena hechos del perfil según el aviso, y MUST NOT incluir experiencias, métricas, títulos o habilidades que no estén en el perfil.

#### Scenario: Aviso de Voice AI
- **WHEN** se prepara una oportunidad del segmento 2
- **THEN** el CV adaptado pone primero los logros de agentes de voz del perfil y conserva todos los datos fácticos sin cambios

#### Scenario: Resumen del CV con pronombres
- **WHEN** el titular o el resumen redactado para el CV usa pronombres que hablan del candidato (primera o tercera persona)
- **THEN** el sistema lo rechaza sin depender del juez y pide una reescritura sin pronombres

#### Scenario: Proyecto independiente en el resumen
- **WHEN** el resumen del CV menciona un proyecto independiente del perfil
- **THEN** el redactor recibe el rol y las fechas de ese proyecto y lo presenta como trabajo aparte, sin ubicarlo dentro de un empleo ni antes o después de uno salvo que las fechas lo digan

#### Scenario: Hechos de bullets distintos
- **WHEN** el resumen del CV combina hechos de dos bullets del perfil
- **THEN** cada cliente, sistema, lista de integraciones o métrica queda atribuido solo a lo que describe su bullet, con el mismo grado de autoría que usa el perfil

### Requirement: Respuestas de formulario
El sistema SHALL redactar respuestas a las preguntas abiertas del formulario del ATS usando solo hechos del perfil y datos públicos de la empresa.

#### Scenario: Pregunta "¿Por qué esta empresa?"
- **WHEN** el formulario incluye una pregunta abierta de motivación
- **THEN** el sistema redacta una respuesta que menciona algo concreto del producto o del aviso y lo conecta con experiencia real del perfil

### Requirement: Email a quien contrata
El sistema SHALL redactar, cuando hay un contacto, un email individual, breve y en inglés que referencie el rol concreto, una prueba de trabajo relevante del perfil y un pedido claro de conversación.

#### Scenario: Email a un fundador
- **WHEN** el contacto principal es un fundador
- **THEN** el email tiene menos de 150 palabras, menciona el rol, incluye un link a un proyecto relevante y pide una llamada corta

### Requirement: Borradores para LinkedIn
El sistema SHALL generar borradores de mensaje de LinkedIn (pedido de referido a conexiones y nota a quien contrata) para copiar a mano, y MUST NOT enviarlos.

#### Scenario: Referido potencial detectado
- **WHEN** una oportunidad tiene una conexión del candidato en la empresa
- **THEN** el digest incluye un borrador de pedido de referido personalizado para esa conexión y el link a su perfil

### Requirement: Revisión por juez
El sistema MUST someter cada material a un juez que evalúa especificidad, veracidad contra el perfil, tono, longitud y nombres correctos; si falla, se reescribe una sola vez y, si vuelve a fallar, va a la cola manual.

#### Scenario: Afirmación no respaldada
- **WHEN** un borrador afirma una experiencia que no está en el perfil
- **THEN** el juez lo rechaza indicando la afirmación y el sistema reescribe una vez sin ella

#### Scenario: Doble rechazo
- **WHEN** el borrador reescrito vuelve a ser rechazado
- **THEN** el sistema no lo envía y lo deriva a la cola manual con los problemas detectados
