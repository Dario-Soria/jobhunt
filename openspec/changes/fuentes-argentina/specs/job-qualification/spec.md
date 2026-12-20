# Spec Delta

## ADDED Requirements

### Requirement: Familias de títulos objetivo
El sistema SHALL reconocer como rol objetivo o adyacente los títulos de cuatro familias, en inglés y en español: preventa (solutions o sales engineer, presales, solutions consultant, value engineer), posventa y entrega (implementación, servicios profesionales, technical account manager, customer o client architect, customer success engineer, delivery o engagement manager), constructor de IA (forward deployed, applied AI, AI engineer, agentes, AI enablement) y automatización e integraciones.

#### Scenario: Título de preventa en español
- **WHEN** un aviso es "Preventa Sr. | Cloud & IA"
- **THEN** el sistema lo trata como rol objetivo

#### Scenario: Título de posventa
- **WHEN** un aviso es "Strategic Client Architect" o "Implementation Consultant"
- **THEN** el sistema lo trata como rol objetivo o adyacente, no como título fuera de la lista

#### Scenario: Título de automatización
- **WHEN** un aviso es "RPA Automation Consultant"
- **THEN** el sistema lo trata como rol adyacente

### Requirement: Descarte por idioma portugués
El sistema SHALL descartar por regla, sin gastar en el LLM, los avisos cuyo título está en portugués o que exigen portugués.

#### Scenario: Título en portugués
- **WHEN** un aviso es "Arquiteto(a) de Soluções Sênior"
- **THEN** el sistema lo descarta con el motivo "idioma: portugués"

#### Scenario: Portugués como requisito
- **WHEN** el título o la descripción piden portugués fluido o avanzado como requisito
- **THEN** el sistema lo descarta con el motivo "idioma: portugués"

#### Scenario: Portugués deseable
- **WHEN** la descripción menciona portugués solo como deseable o como una ventaja
- **THEN** el sistema no lo descarta por idioma

### Requirement: Presencial o híbrido solo en Buenos Aires
El sistema SHALL aceptar avisos presenciales o híbridos solo cuando están en la Ciudad de Buenos Aires o en la provincia de Buenos Aires, cualquiera sea la fuente.

#### Scenario: Híbrido en Buenos Aires
- **WHEN** un aviso es híbrido en Buenos Aires
- **THEN** el sistema lo considera elegible por ubicación

#### Scenario: Presencial o híbrido en otra provincia
- **WHEN** un aviso es presencial o híbrido en Córdoba, Argentina
- **THEN** el sistema lo descarta con el motivo de ubicación

#### Scenario: Otra provincia sin dato de modalidad
- **WHEN** un aviso está ubicado en otra provincia argentina y no dice si es remoto, híbrido o presencial
- **THEN** el sistema lo trata como ubicación ambigua y decide con la descripción completa
