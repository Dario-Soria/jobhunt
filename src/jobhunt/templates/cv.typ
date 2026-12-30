// CV de una página con el template silver-dev-cv (copia local, sin red).
// Los datos llegan como JSON: ningún texto del perfil o del aviso se interpreta como marcado.
#import "silver-dev-cv.typ": *

#let d = json("data.json")

#set page(paper: "us-letter")
#set par(justify: false)

#show: cv.with(
  font-type: "Times New Roman",
  continue-header: "false",
  name: d.name,
  address: d.address,
  lastupdated: "false",
  pagecount: "false",
  contacts: d.contacts.map(c => if c.link != "" { (text: c.text, link: c.link) } else { (text: c.text) }),
)

#set document(author: d.name, title: d.name + " - CV")

#let bullets(items) = if items.len() > 0 { list(..items.map(b => [#b])) }

#section[Why #d.company should hire me]
#descript[#d.why_hire]

#sectionsep
#section("Experience")
#for e in d.experience {
  job(
    position: e.position,
    institution: if e.url != "" [#e.company | #link(e.url)[#e.url_text]] else [#e.company],
    location: e.location,
    date: e.dates,
    description: [
      #if e.previous != "" [ \ #text(style: "italic")[#e.previous] ]
      #bullets(e.bullets)
    ],
  )
}

#sectionsep
#section("Skills")
#for line in d.skills { oneline-title-item(title: line.title, content: line.items.join(", ")) }
#if d.languages != "" { oneline-title-item(title: "Languages", content: d.languages) }

#if d.projects.len() > 0 [
  #sectionsep
  #section("Projects")
  #for p in d.projects {
    project(
      title: if p.url != "" [#p.name | #link(p.url)[#p.url_text]] else [#p.name],
      date: p.dates,
      description: bullets(p.bullets),
    )
  }
]

#sectionsep
#section("Education")
#for ed in d.education [#descript[#ed] \ ]
#if d.certifications.len() > 0 { oneline-title-item(title: "Certifications", content: d.certifications.join("; ")) }

#context [#metadata(counter(page).final().first()) <page-count>]
