# Spec Delta

## Purpose

Genera los materiales de cada oportunidad calificada (CV adaptado, respuestas de formulario, email y borradores para LinkedIn) y los somete a una revisión automática de calidad y veracidad antes de cualquier envío.

## ADDED Requirements

### Requirement: CV de una sola página
El CV generado para una oportunidad MUST ocupar exactamente una página. El sistema SHALL comprobarlo sobre el PDF generado y, si se excede, recortar primero el contenido menos relevante para el aviso.

#### Scenario: El contenido elegido excede una página
- **WHEN** el contenido seleccionado para un aviso ocupa más de una página
- **THEN** el sistema quita contenido empezando por el menos relevante hasta que el PDF tiene una sola página

#### Scenario: No entra ni con el recorte máximo
- **WHEN** el CV sigue ocupando más de una página después de aplicar todos los recortes permitidos
- **THEN** el sistema no usa ese CV para postular, deriva la oportunidad a la cola manual indicando el motivo y lo informa en el reporte

#### Scenario: El recorte conserva la trayectoria
- **WHEN** el sistema recorta contenido para llegar a una página
- **THEN** todas las empresas del perfil siguen apareciendo con sus fechas

### Requirement: Logros de proyectos elegidos para el aviso
Los logros que el CV muestra de cada proyecto SHALL ser los más relevantes para el aviso, en orden de relevancia, y no los primeros del perfil. Cuando lo que pide el aviso se demuestra sobre todo con los proyectos, el recorte a una página MUST quitar contenido de la experiencia antes que de los proyectos.

#### Scenario: El logro más relevante no es el primero del perfil
- **WHEN** el logro de un proyecto que mejor responde al aviso no es el primero en el perfil
- **THEN** ese logro aparece primero en el proyecto y sigue en el CV después de cualquier recorte

#### Scenario: Aviso cuyo requisito principal está en un proyecto
- **WHEN** la selección indica que los proyectos son la evidencia principal para el aviso y el CV excede una página
- **THEN** el sistema recorta primero logros de la experiencia, habilidades y certificaciones, y los proyectos recién al final

#### Scenario: La selección no ordena los logros de un proyecto que se muestra
- **WHEN** la selección no trae el orden de los logros de un proyecto que el CV muestra, incluso después de pedirla de nuevo
- **THEN** el sistema no usa ese CV para postular, deriva la oportunidad a la cola manual indicando el motivo y lo informa en el reporte

### Requirement: CV para un rol técnico
Cuando el perfil agrupa sus habilidades, la sección Skills SHALL mostrar una línea por grupo, con los grupos ordenados por la relevancia de sus habilidades para el aviso. El puesto actual SHALL mostrarse como experiencia, con hasta 5 logros, y un puesto anterior que terminó este año o el anterior SHALL mostrar hasta 3. Cuando la evidencia principal para el aviso es el puesto actual, el recorte a una página MUST quitar primero contenido de proyectos, certificaciones, puestos anteriores y habilidades.

#### Scenario: Perfil con habilidades agrupadas
- **WHEN** el perfil define grupos de habilidades y la selección elige habilidades de varios grupos
- **THEN** el CV muestra una línea por grupo, empezando por el grupo de la habilidad más relevante, y lo que no tiene grupo va en una línea "Other"

#### Scenario: Aviso cuyo requisito principal está en el puesto actual
- **WHEN** la selección indica que el puesto actual es la evidencia principal y el CV excede una página
- **THEN** el sistema recorta primero proyectos, certificaciones, puestos anteriores y habilidades, y los logros del puesto actual recién al final

### Requirement: Sección inicial dirigida a la empresa
El CV SHALL abrir, inmediatamente después de los datos de contacto, con una sección titulada "Why <empresa> should hire me" con el nombre de la empresa del aviso. Su texto SHALL tener 2 o 3 oraciones que conecten un hecho del perfil con algo que el aviso dice que la empresa busca o valora, y MUST NOT afirmar nada sobre la empresa que el aviso no diga.

#### Scenario: Aviso que describe la misión de la empresa
- **WHEN** el aviso describe la misión o los valores de la empresa
- **THEN** el texto menciona esa misión o valor y lo vincula con una experiencia concreta del perfil

#### Scenario: Aviso sin misión ni valores
- **WHEN** el aviso solo describe el rol y sus requisitos
- **THEN** el texto se apoya en lo que pide el rol y no atribuye a la empresa una misión o valores

#### Scenario: Aviso publicado por un intermediario
- **WHEN** quien publica el aviso es una consultora o plataforma que no nombra al cliente final
- **THEN** el título usa el nombre de quien publica y el texto se centra en lo que pide el rol

#### Scenario: Nombre de la empresa en el título
- **WHEN** se genera el CV para un aviso
- **THEN** el nombre de la empresa en el título coincide con el del aviso

### Requirement: Puestos de una misma empresa agrupados
El CV SHALL mostrar los puestos consecutivos en una misma empresa como un único bloque, con el rango total de fechas, la progresión de cargos y como máximo 3 logros en total. El perfil MUST conservar cada puesto por separado.

#### Scenario: Cuatro puestos consecutivos en la misma empresa
- **WHEN** el perfil tiene cuatro puestos consecutivos en una misma empresa
- **THEN** el CV muestra un solo bloque para esa empresa con la fecha de inicio del primer puesto, la de fin del último, los cuatro cargos y hasta 3 logros

#### Scenario: Formularios que piden el historial
- **WHEN** un formulario pide el historial laboral puesto por puesto
- **THEN** el sistema responde con los puestos individuales del perfil y sus fechas

### Requirement: Límites de contenido del CV
El CV SHALL incluir como máximo 2 proyectos y 3 certificaciones, elegidos por su relevancia para el aviso, y MUST NOT incluir proyectos o certificaciones que no estén en el perfil.

#### Scenario: Perfil con cuatro proyectos
- **WHEN** el perfil tiene cuatro proyectos
- **THEN** el CV muestra los 2 más relevantes para el aviso

#### Scenario: Perfil con seis certificaciones
- **WHEN** el perfil tiene seis certificaciones
- **THEN** el CV muestra como máximo 3

### Requirement: Formato del CV
El CV SHALL entregarse en PDF, en una sola columna, con texto seleccionable, sin fotos ni imágenes y sin estrellas, barras, puntajes ni descriptores de nivel para las habilidades. El encabezado SHALL contener solo el nombre, la ciudad y el país, y los datos de contacto; MUST NOT incluir zona horaria ni modalidad de trabajo.

#### Scenario: Perfil con foto cargada
- **WHEN** el perfil tiene una foto configurada
- **THEN** el CV no la incluye

#### Scenario: Perfil con zona horaria
- **WHEN** el perfil tiene una zona horaria cargada
- **THEN** el encabezado del CV muestra solo la ciudad y el país

#### Scenario: Lista de habilidades
- **WHEN** se genera el CV
- **THEN** las habilidades aparecen como una lista de nombres sin indicadores de nivel

### Requirement: Orden de secciones del CV
El CV SHALL presentar sus secciones en este orden: datos de contacto, sección inicial dirigida a la empresa, experiencia, habilidades, proyectos y educación. Las certificaciones SHALL aparecer dentro de educación y los idiomas dentro de habilidades.

#### Scenario: CV con todas las secciones
- **WHEN** se genera el CV de un perfil con experiencia, habilidades, proyectos, educación y certificaciones
- **THEN** la experiencia aparece antes que las habilidades, y los proyectos antes que la educación

#### Scenario: Perfil sin proyectos
- **WHEN** el perfil no tiene proyectos
- **THEN** el CV omite la sección de proyectos y mantiene el orden del resto

### Requirement: Sección de habilidades solo técnica
La sección de habilidades del CV SHALL listar únicamente tecnologías, herramientas, lenguajes, plataformas y dominios técnicos del perfil. MUST NOT incluir procesos, metodologías ni funciones de trabajo, ni el nombre de la empresa a la que se postula. El perfil SHALL guardar los procesos en una lista aparte, que cuenta como hechos pero no se lista como habilidad.

#### Scenario: Proceso cargado en el perfil
- **WHEN** el perfil tiene "Proof of Concept" en su lista de procesos
- **THEN** el CV no lo muestra en la sección de habilidades, aunque la selección lo pida

#### Scenario: Postulación a una empresa cuyo nombre figura como herramienta
- **WHEN** se genera el CV para una empresa cuyo nombre coincide con una habilidad del perfil
- **THEN** esa habilidad no aparece en la sección de habilidades

#### Scenario: Empresa cargada como habilidad en el perfil
- **WHEN** el perfil lista como habilidad una empresa donde el candidato trabajó o el emisor de una certificación
- **THEN** el perfil no carga y el error nombra la habilidad

#### Scenario: Mismo ítem como proceso y como habilidad
- **WHEN** el perfil tiene el mismo ítem en procesos y en habilidades
- **THEN** el perfil no carga y el error nombra el ítem

### Requirement: Certificaciones con el emisor separado
El perfil SHALL guardar el emisor de cada certificación en un campo propio, y el CV SHALL mostrarla como el nombre seguido del emisor entre paréntesis.

#### Scenario: Certificación con emisor
- **WHEN** el perfil tiene una certificación con nombre y emisor
- **THEN** el CV la muestra como "Nombre (Emisor)"

#### Scenario: Emisor escrito dentro del nombre
- **WHEN** el nombre de una certificación incluye el emisor separado por un guion o una raya
- **THEN** el perfil no carga y el error indica que el emisor va en su campo

### Requirement: Formato de fechas y guiones
El CV SHALL escribir todos los rangos de fechas con un mismo formato, con un guion simple entre espacios, y MUST NOT contener rayas tipográficas en ningún texto, vengan del perfil, del aviso o del texto generado.

#### Scenario: Rango de fechas de un puesto
- **WHEN** un puesto va de marzo de 2025 a noviembre de 2026
- **THEN** el CV muestra "Mar 2025 - Nov 2026"

#### Scenario: Raya tipográfica en el perfil
- **WHEN** un logro, una certificación o la educación del perfil contienen una raya
- **THEN** el CV la muestra como guion simple y el perfil no se modifica

### Requirement: Solo se usa un CV del formato vigente
El sistema MUST NOT enviar, adjuntar ni ofrecer para postular a mano un CV generado con un formato anterior al vigente. Las postulaciones pendientes que tengan uno SHALL recibir un CV nuevo en la siguiente preparación.

#### Scenario: Postulación preparada con un CV anterior
- **WHEN** una postulación lista para enviar tiene un CV generado con un formato anterior
- **THEN** el sistema genera un CV nuevo antes de enviarla y la postulación conserva su estado

#### Scenario: No se pudo regenerar
- **WHEN** el CV anterior no se pudo reemplazar todavía
- **THEN** el envío de esa postulación queda bloqueado y el CV anterior no se sube ni se adjunta

#### Scenario: Postulación en la cola manual
- **WHEN** una postulación de la cola manual tiene un CV de un formato anterior
- **THEN** la página de pendientes no ofrece ese CV e indica que se va a generar de nuevo

#### Scenario: El CV regenerado es rechazado
- **WHEN** el CV nuevo de una postulación preparada no pasa la revisión
- **THEN** la postulación pasa a la cola manual con el motivo

### Requirement: Comprobación previa de la generación de CV
El sistema SHALL comprobar, antes de preparar postulaciones, que puede generar un CV. Si no puede, MUST detener la preparación sin usar el LLM e informar el motivo en el aviso de fallas.

#### Scenario: Falta el compilador o la fuente
- **WHEN** el compilador del CV o su fuente no están disponibles en la PC
- **THEN** la preparación se detiene sin llamadas al LLM y el aviso de fallas indica qué falta

### Requirement: Link a GitHub opcional
El perfil SHALL permitir indicar si el link a GitHub se muestra en el CV. Si está desactivado, el CV MUST NOT incluirlo.

#### Scenario: Link desactivado
- **WHEN** el perfil indica que el link a GitHub no se muestra
- **THEN** el CV no incluye el link a GitHub y sí el de LinkedIn

#### Scenario: Link activado
- **WHEN** el perfil indica que el link a GitHub se muestra y tiene una dirección cargada
- **THEN** el CV lo incluye en los datos de contacto

### Requirement: Revisión de redacción del CV
El juez MUST rechazar un CV cuyo texto inicial sirva sin cambios para otra empresa, que tenga errores de ortografía o de tipeo, o que tenga logros redactados en primera persona. La primera persona SHALL estar permitida solo en la sección inicial.

#### Scenario: Texto inicial genérico
- **WHEN** el texto inicial no menciona nada concreto del aviso ni de la empresa
- **THEN** el juez lo rechaza indicando que es genérico y el sistema lo reescribe una vez

#### Scenario: Error de tipeo
- **WHEN** el CV contiene una palabra mal escrita
- **THEN** el juez lo rechaza indicando la palabra

#### Scenario: Logro en primera persona
- **WHEN** un logro de la sección de experiencia está redactado en primera persona
- **THEN** el juez lo rechaza indicando el logro
