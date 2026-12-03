# Spec Delta

## Purpose

Encuentra, para cada oportunidad calificada, a las personas que pueden mover la candidatura (conexiones que podrían referir, quien contrata o fundadores) y la forma de contactarlas.

## ADDED Requirements

### Requirement: Detección de referidos potenciales
El sistema SHALL identificar, para cada oportunidad calificada, las conexiones del candidato cuya empresa actual coincide con la empresa de la oportunidad.

#### Scenario: Conexión trabaja en la empresa
- **WHEN** una oportunidad es de una empresa donde trabaja una conexión importada
- **THEN** el sistema asocia esa conexión como referido potencial y lo destaca en el digest

#### Scenario: Sin conexiones en la empresa
- **WHEN** ninguna conexión trabaja en la empresa
- **THEN** el sistema registra que no hay referidos y sigue con la búsqueda de quien contrata

### Requirement: Identificación de quien contrata
El sistema SHALL intentar identificar a la persona responsable del rol (líder de Solutions/FDE/CS o fundador en empresas chicas) usando solo fuentes públicas y gratuitas, sin LinkedIn automatizado.

#### Scenario: Contacto publicado en el aviso de HN
- **WHEN** el aviso de HN incluye un email de contacto
- **THEN** el sistema registra ese email como contacto principal con origen "publicado"

#### Scenario: Startup chica sin contacto publicado
- **WHEN** la empresa es una startup de etapa temprana sin contacto en el aviso
- **THEN** el sistema busca a los fundadores o al líder del área en el sitio público o en la organización de GitHub de la empresa

### Requirement: Verificación de emails
El sistema MUST clasificar cada email como "publicado", "verificado" o "no verificado", y MUST NOT enviar automáticamente a direcciones no verificadas.

#### Scenario: Email deducido por patrón en dominio catch-all
- **WHEN** el email se dedujo por patrón y el dominio acepta cualquier dirección
- **THEN** el sistema lo marca "no verificado" y la oportunidad va a la cola manual para el canal email

### Requirement: Sin contacto disponible
El sistema SHALL seguir solo con la postulación por ATS cuando no encuentra un contacto confiable.

#### Scenario: Ningún contacto encontrado
- **WHEN** no se encuentra ni referido ni email confiable
- **THEN** el sistema prepara solo la postulación por ATS y lo indica en el digest
