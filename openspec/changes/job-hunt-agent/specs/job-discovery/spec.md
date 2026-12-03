# Spec Delta

## Purpose

Recolecta periódicamente avisos de trabajo desde fuentes gratuitas y los normaliza y deduplica en un único registro de oportunidades.

## ADDED Requirements

### Requirement: Recolección desde fuentes gratuitas configuradas
El sistema SHALL recolectar avisos en cada corrida desde todas las fuentes habilitadas en la configuración, usando solo acceso gratuito y sin login.

#### Scenario: Corrida programada
- **WHEN** se dispara una corrida con las fuentes Greenhouse, Lever, Ashby, HN "Who is hiring?", YC Jobs, Get on Board, Himalayas, RemoteOK, We Work Remotely, boards de portfolio de VCs y aijobs.net habilitadas
- **THEN** el sistema consulta cada fuente y registra cuántos avisos obtuvo de cada una

### Requirement: Registro curado de empresas para ATS
El sistema SHALL consultar los ATS públicos solo para las empresas del registro curado (nombre, segmento, tipo de ATS, identificador del board), y MUST NOT agregar empresas al registro sin aprobación del candidato.

#### Scenario: Empresa del registro con board en Ashby
- **WHEN** el registro contiene una empresa con ATS Ashby y su identificador de board
- **THEN** el sistema obtiene sus avisos publicados del board público de Ashby

#### Scenario: Empresa nueva detectada en otra fuente
- **WHEN** aparece en HN o YC una empresa de un segmento objetivo que no está en el registro
- **THEN** el sistema la propone en el digest y no la agrega hasta que el candidato la apruebe

### Requirement: Normalización a un modelo común
El sistema SHALL normalizar cada aviso a un modelo común con empresa, título, texto de ubicación, indicadores de remoto, URL de postulación, tipo de ATS, fecha de publicación y fuente.

#### Scenario: Aviso de HN en texto libre
- **WHEN** se obtiene un comentario de HN con el formato "Empresa | Rol | REMOTE | ..."
- **THEN** el sistema extrae empresa, rol, modalidad y links o emails de contacto en el modelo común

### Requirement: Deduplicación entre fuentes y corridas
El sistema MUST registrar una sola oportunidad por aviso aunque aparezca en varias fuentes o en varias corridas.

#### Scenario: Mismo aviso en dos fuentes
- **WHEN** el mismo rol de la misma empresa aparece en Himalayas y en el board de Greenhouse de la empresa
- **THEN** el sistema conserva una única oportunidad, prefiere la URL del ATS original y registra ambas fuentes

#### Scenario: Aviso ya conocido
- **WHEN** una corrida vuelve a obtener un aviso registrado previamente
- **THEN** el sistema no lo procesa de nuevo y actualiza la fecha en que se vio por última vez

#### Scenario: Mismo rol publicado una vez por país
- **WHEN** la empresa publica el mismo rol como avisos separados por país (por ejemplo Colombia, LATAM y Argentina)
- **THEN** el sistema conserva una única oportunidad con la variante más cercana al candidato (Argentina antes que una región que la incluya, y esta antes que otro país), y si la oportunidad estaba descartada por ubicación vuelve a calificarse

### Requirement: Detección de avisos cerrados
El sistema SHALL marcar como cerrada una oportunidad cuyo aviso deja de aparecer en su fuente original durante dos corridas consecutivas.

#### Scenario: Aviso retirado
- **WHEN** un aviso de Lever no aparece en dos corridas seguidas
- **THEN** el sistema lo marca como cerrado y cancela envíos pendientes asociados que no se hayan realizado

### Requirement: Uso respetuoso de las fuentes
El sistema MUST respetar los límites de ritmo de cada fuente y MUST continuar la corrida si una fuente falla.

#### Scenario: Fuente caída
- **WHEN** una fuente devuelve error o timeout
- **THEN** el sistema registra el fallo, sigue con las demás fuentes y lo reporta en el digest
