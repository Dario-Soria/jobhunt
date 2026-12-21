# Spec Delta

## Purpose

Lleva el estado de cada oportunidad de punta a punta, programa los seguimientos, detecta respuestas y resume todo en un digest diario para el candidato.

## ADDED Requirements

### Requirement: Estados de la oportunidad
El sistema SHALL mantener para cada oportunidad un estado (nueva, descartada, calificada, preparada, en cola manual, enviada, seguimiento enviado, respondida, cerrada) con el historial de cambios y sus fechas.

#### Scenario: Transición registrada
- **WHEN** una oportunidad pasa de "preparada" a "enviada"
- **THEN** el sistema guarda el nuevo estado y la fecha y el motivo de la transición

### Requirement: Corridas idempotentes
El sistema MUST poder reejecutarse sin duplicar envíos ni procesamiento, y MUST evitar que dos corridas se ejecuten a la vez.

#### Scenario: Corrida repetida
- **WHEN** se ejecuta una corrida justo después de otra
- **THEN** no se repite ningún envío ni se recalculan puntajes ya existentes

#### Scenario: Corrida solapada
- **WHEN** se dispara una corrida mientras otra sigue en curso
- **THEN** la nueva termina sin hacer nada y lo registra en el log

### Requirement: Detección de respuestas
El sistema SHALL revisar en cada corrida los hilos de email enviados y marcar como "respondida" la oportunidad cuando hay una respuesta de un tercero.

#### Scenario: Respuesta del contacto
- **WHEN** el contacto responde un email enviado por el sistema
- **THEN** la oportunidad pasa a "respondida", se cancelan sus seguimientos y se destaca al principio del digest

### Requirement: Seguimiento automático único
El sistema SHALL enviar un único seguimiento por email a los 6 días hábiles sin respuesta, sujeto a las mismas barandas que el primer envío, y MUST NOT enviar más de un seguimiento por contacto.

#### Scenario: Sin respuesta a los 6 días hábiles
- **WHEN** pasan 6 días hábiles desde un email sin respuesta y la oportunidad sigue abierta
- **THEN** el sistema envía un seguimiento breve en el mismo hilo

#### Scenario: Aviso cerrado antes del seguimiento
- **WHEN** la oportunidad se cerró antes de la fecha del seguimiento
- **THEN** el sistema cancela el seguimiento

### Requirement: Digest diario
El sistema SHALL enviar al candidato un digest diario por email con: respuestas detectadas, envíos del día (o "habría enviado" en modo sombra), los ítems que entraron a la cola manual desde el digest anterior con links y motivos, borradores de LinkedIn, empresas propuestas para el registro, fuentes con errores y métricas de volumen y costo de LLM.

El digest MUST NOT repetir ítems de la cola manual que ya salieron en un digest anterior, aunque sigan sin resolver.

#### Scenario: Día con cola manual
- **WHEN** entraron oportunidades a la cola manual desde el digest anterior
- **THEN** el digest las lista ordenadas por segmento y puntaje, con el link para completarlas y el motivo

#### Scenario: Ítem manual de una pasada anterior sin resolver
- **WHEN** un ítem de la cola manual ya salió en un digest anterior y el candidato no lo resolvió
- **THEN** el digest siguiente no lo lista ni lo cuenta, y el ítem sigue en la página de pendientes

### Requirement: Resumen diario por mail
El sistema SHALL mandar al candidato todos los días a las 13:00 un resumen por email con cada corrida programada del período y su resultado (bien, con errores, falló o no corrió), lo que hizo (avisos nuevos, puntuados, calificados, materiales, envíos, respuestas), lo que no hizo o quedó pendiente (calificados sin preparar y por qué, fuentes con error, los ítems que entraron a la cola manual en el período) y el costo de LLM. El resumen MUST NOT repetir ítems de la cola manual que ya salieron en un resumen anterior, aunque sigan sin resolver. El resumen MUST salir aunque las corridas del día hayan fallado, y MUST cubrir desde el último resumen enviado si hubo días sin enviar. Después del resumen el sistema MUST NOT ejecutar corridas programadas hasta el día siguiente, aunque la PC se prenda tarde.

#### Scenario: Día con una corrida caída y otra que no se hizo
- **WHEN** la corrida de las 08:00 no se ejecutó porque la PC estaba apagada y la de las 12:00 falló en la preparación
- **THEN** el resumen de las 13:00 las marca como "falló" (con el error) y "no corrió", y el asunto lo dice

#### Scenario: Ítems manuales de días anteriores
- **WHEN** quedan sin resolver ítems de la cola manual que ya salieron en un resumen anterior y la corrida de hoy sumó otros nuevos
- **THEN** el resumen lista y cuenta solo los de hoy

#### Scenario: La PC se prende después del resumen
- **WHEN** la PC estuvo apagada a las 12:00 y se prende a las 15:00
- **THEN** la corrida programada de las 12:00 se omite y no se hace nada hasta las 08:00 del día siguiente

#### Scenario: Mail no configurado
- **WHEN** no hay forma de mandar el mail
- **THEN** el resumen queda en `data/reports`, el log registra el error y la ventana del próximo resumen no avanza

### Requirement: Aviso de fallas y corridas tolerantes
El sistema MUST seguir con las demás etapas cuando una etapa de la corrida falla, MUST registrar el error en la corrida y SHALL avisar al candidato por email en el momento, como mucho una vez por día. Un aviso cuya preparación falla SHALL reintentarse en las corridas siguientes y, después de 3 intentos, MUST pasar a la cola manual para no seguir gastando LLM.

#### Scenario: Falla al generar el PDF del CV
- **WHEN** no se puede generar el PDF del CV de un aviso calificado
- **THEN** la corrida sigue con el envío y el digest, el error queda registrado, el candidato recibe un aviso por email y el aviso se reintenta en la próxima corrida

### Requirement: Página de pendientes
El sistema MUST regenerar en cada corrida una página local con cada ítem sin resolver de la cola manual: motivo, link para abrir la postulación, CV adaptado, respuestas y borradores con botón de copiar, y el comando para marcarlo como hecho. MUST ofrecer un acceso directo en el escritorio que la regenere y la abra, y un comando que deje cargado en Chrome, sin enviar, el formulario de un pendiente de un ATS soportado.

#### Scenario: Pendiente por CAPTCHA
- **WHEN** una postulación de Ashby está en la cola manual por CAPTCHA
- **THEN** la página la muestra con el link, la ruta del CV, las respuestas que el agente cargó y el comando `jobhunt queue fill <n>`

#### Scenario: Pendiente resuelto
- **WHEN** el candidato marca un pendiente como hecho
- **THEN** la página se regenera sin ese ítem

### Requirement: Control de costo de LLM
El sistema SHALL registrar el costo de cada llamada al LLM y MUST detener las etapas que usan LLM en una corrida cuando se supera el tope diario configurado.

#### Scenario: Tope de costo superado
- **WHEN** el costo acumulado del día supera el tope
- **THEN** el sistema deja pendientes las etapas con LLM y lo informa en el digest
