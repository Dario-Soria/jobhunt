# Spec Delta

## Purpose

Envía de forma autónoma postulaciones por ATS y emails aprobados por el juez, siempre detrás de barandas que protegen la reputación del candidato y derivan a una persona todo lo que no se puede resolver con seguridad.

## ADDED Requirements

### Requirement: Modo sombra
El sistema SHALL tener un modo sombra, activo por defecto, en el que recorre todo el flujo de envío pero no envía nada y registra el contenido completo que habría enviado.

#### Scenario: Corrida en modo sombra
- **WHEN** el modo sombra está activo y una postulación pasa todas las barandas
- **THEN** el sistema no envía y registra "habría enviado" con el destinatario, los archivos y el texto completos

### Requirement: Interruptor de emergencia
El sistema MUST detener todo envío de inmediato cuando existe el archivo de interrupción configurado.

#### Scenario: Archivo de interrupción presente
- **WHEN** existe el archivo de interrupción al momento de enviar
- **THEN** el sistema no envía nada en esa corrida y lo informa en el digest

### Requirement: Barandas previas a cada envío
Antes de cada envío el sistema MUST verificar: puntaje mayor o igual al umbral, aprobación del juez, tope diario del canal no alcanzado, ningún contacto a la misma empresa en los últimos 30 días y destinatario verificado (para email).

#### Scenario: Tope diario alcanzado
- **WHEN** ya se enviaron las postulaciones máximas del día
- **THEN** el sistema deja las restantes pendientes para la corrida siguiente, en orden de prioridad

#### Scenario: Empresa contactada recientemente
- **WHEN** la empresa recibió un envío del candidato hace menos de 30 días
- **THEN** el sistema no envía y deja la oportunidad en espera hasta que se cumpla el plazo

### Requirement: Postulación automática por ATS
El sistema SHALL completar y enviar formularios de Greenhouse, Lever y Ashby con el CV adaptado y las respuestas aprobadas, y SHALL confirmar el envío detectando la página o el mensaje de confirmación.

#### Scenario: Envío confirmado
- **WHEN** el formulario se envía y aparece la confirmación del ATS
- **THEN** el sistema registra la postulación como enviada con fecha y captura

#### Scenario: Sin confirmación
- **WHEN** tras enviar no aparece confirmación
- **THEN** el sistema marca la postulación como "incierta" y la deriva a la cola manual

### Requirement: Derivación a la cola manual
El sistema MUST derivar a la cola manual, con el formulario precargado, el link y el motivo, toda postulación con CAPTCHA, campos sensibles que no puede responder según candidate-profile, campos que no puede responder con el perfil o ATS sin adaptador, y MUST NOT resolver ni evadir CAPTCHAs.

#### Scenario: CAPTCHA en el formulario
- **WHEN** el formulario presenta un CAPTCHA
- **THEN** el sistema se detiene, guarda el estado precargado y deriva la postulación a la cola manual con motivo "CAPTCHA"

### Requirement: Pestaña lista para terminar a mano
Cuando una postulación por ATS se deriva a la cola manual después de abrir el formulario, el sistema MUST dejarlo precargado en una pestaña de Chrome que siga abierta al terminar la corrida, con un aviso de qué falta y los campos sin completar marcados. MUST NOT tocar el CAPTCHA ni enviar desde esa pestaña. Sin Chrome disponible, MUST seguir con el navegador propio y avisar en la cola manual que no quedó pestaña.

#### Scenario: CAPTCHA al enviar
- **WHEN** al tocar enviar aparece un desafío CAPTCHA visible
- **THEN** el sistema deja la pestaña abierta con el formulario lleno y un aviso que pide resolver el CAPTCHA y volver a tocar enviar, y deriva la postulación a la cola manual

#### Scenario: Campo que el sistema no puede responder
- **WHEN** el formulario tiene un campo requerido sensible o sin respuesta en el perfil
- **THEN** el sistema completa el resto, deja la pestaña abierta, marca ese campo y lo lleva a la vista

### Requirement: Conciliación de pestañas terminadas
Al empezar cada etapa de envío, el sistema MUST revisar las pestañas que dejó para el candidato: si una muestra la confirmación del ATS, MUST registrar la postulación como enviada, resolver su ítem de la cola manual y cerrar la pestaña.

#### Scenario: El candidato terminó el envío
- **WHEN** en la corrida siguiente la pestaña de una postulación derivada muestra la confirmación del ATS
- **THEN** el sistema registra el envío, resuelve el ítem de la cola manual, pasa la oportunidad a "sent" y cierra la pestaña

#### Scenario: El candidato envió y cerró la ventana
- **WHEN** la pestaña ya no existe (el candidato la cerró o cerró Chrome) y el historial de ese Chrome muestra la página de confirmación de esa postulación
- **THEN** el sistema registra el envío igual que si hubiera visto la pestaña y aprende las respuestas de la foto del formulario guardada al tocar Enviar

#### Scenario: Pestaña pendiente
- **WHEN** una oportunidad ya tiene una pestaña abierta sin confirmación
- **THEN** el sistema no abre otra pestaña para la misma oportunidad

#### Scenario: Autorización de trabajo respondible
- **WHEN** un aviso elegible ubicado en "Remote - LATAM" tiene una pregunta genérica de autorización de trabajo y el perfil tiene la respuesta fija
- **THEN** el sistema completa esa pregunta con la respuesta del perfil y no deriva la postulación a la cola manual por ese motivo

#### Scenario: ATS sin adaptador
- **WHEN** la URL de postulación es de un ATS no soportado y el aviso no se encuentra en un portal soportado de la empresa
- **THEN** el sistema deriva la oportunidad a la cola manual con el CV y las respuestas listos

### Requirement: Aprendizaje de las respuestas del candidato
El sistema MUST guardar las respuestas que el candidato completa a mano en las pestañas preparadas y MUST reusarlas en preguntas iguales de formularios futuros. MUST NOT guardar campos sensibles (salario, autorización de trabajo, declaraciones legales, datos demográficos), lo que el perfil ya responde ni lo que completó el agente sin cambios.

#### Scenario: Pregunta ya respondida por el candidato
- **WHEN** un formulario nuevo trae una pregunta que el candidato respondió a mano en otra postulación
- **THEN** el sistema la completa con esa respuesta, incluidas casillas múltiples y desplegables donde el candidato eligió otra opción que la del perfil

#### Scenario: Envío entre corridas
- **WHEN** el candidato completa y envía el formulario antes de la corrida siguiente
- **THEN** el sistema aprende las respuestas a partir de la foto del formulario tomada al tocar Enviar

#### Scenario: Salario completado a mano
- **WHEN** el candidato completa la pregunta de salario
- **THEN** el sistema no la guarda y la próxima vez la vuelve a dejar para el candidato

### Requirement: Avisos de agregadores resueltos al ATS de la empresa
Cuando un aviso a postular viene de un agregador o de un ATS sin adaptador, el sistema MUST buscar el portal Greenhouse, Lever o Ashby de la empresa (registro primero, después por nombre) y el mismo aviso por título. Si lo encuentra, MUST postular en ese formulario. Si no, MUST derivar a la cola manual con el motivo. Un portal hallado de una empresa fuera del registro MUST quedar como empresa propuesta, nunca activa.

#### Scenario: Aviso de agregador con el mismo aviso en el portal de la empresa
- **WHEN** un aviso de Himalayas tiene el mismo título que un aviso del portal Greenhouse de la empresa
- **THEN** el sistema cambia el link de postulación al formulario de Greenhouse y lo llena como cualquier aviso de ATS

#### Scenario: El aviso ya no está en el portal
- **WHEN** la empresa tiene portal pero ningún aviso coincide con el título
- **THEN** el sistema deriva a la cola manual indicando que el aviso puede estar cerrado

#### Scenario: Portal de una empresa fuera del registro
- **WHEN** el portal hallado es de una empresa que no está en el registro
- **THEN** la empresa queda propuesta con su ATS y slug, a la espera de aprobación

### Requirement: Envío de emails desde la cuenta del candidato
El sistema SHALL enviar cada email aprobado de forma individual desde la cuenta de Gmail del candidato, sin pixeles de seguimiento, y SHALL guardar el identificador del hilo.

#### Scenario: Email enviado
- **WHEN** un email pasa todas las barandas fuera del modo sombra
- **THEN** el sistema lo envía desde la cuenta del candidato y guarda el hilo asociado a la oportunidad

### Requirement: LinkedIn fuera de la automatización
El sistema MUST NOT realizar ninguna acción automatizada en LinkedIn con la cuenta o la sesión del candidato: ni navegar, ni enviar mensajes o invitaciones, ni postular. Leer la búsqueda pública de avisos sin iniciar sesión no usa la cuenta y se rige por `job-discovery`.

#### Scenario: Aviso que solo acepta Easy Apply
- **WHEN** la única vía de postulación es Easy Apply de LinkedIn
- **THEN** el sistema deriva la oportunidad a la cola manual con los materiales listos
