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
El sistema SHALL enviar al candidato un digest diario por email con: respuestas detectadas, envíos del día (o "habría enviado" en modo sombra), cola manual con links y motivos, borradores de LinkedIn, empresas propuestas para el registro, fuentes con errores y métricas de volumen y costo de LLM.

#### Scenario: Día con cola manual
- **WHEN** hay oportunidades en la cola manual
- **THEN** el digest las lista ordenadas por segmento y puntaje, con el link para completarlas y el motivo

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
