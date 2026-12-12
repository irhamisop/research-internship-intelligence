"use strict";

const state = {
  token: sessionStorage.getItem("rii_token") || "",
  user: null,
  authMode: "login",
  disciplines: [],
};

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null) continue;
    if (k === "className") node.className = v;
    else if (k === "textContent") node.textContent = v;
    else if (k.startsWith("on") && typeof v === "function") {
      node.addEventListener(k.slice(2).toLowerCase(), v);
    } else {
      node.setAttribute(k, String(v));
    }
  }
  for (const child of Array.isArray(children) ? children : [children]) {
    if (child === null || child === undefined) continue;
    if (typeof child === "string") node.appendChild(document.createTextNode(child));
    else node.appendChild(child);
  }
  return node;
}

function showBanner(msg, type = "info") {
  const b = document.getElementById("global-banner");
  b.textContent = msg;
  b.className = `status-banner show ${type}`;
  if (type !== "error") {
    setTimeout(() => {
      if (b.textContent === msg) b.className = "status-banner";
    }, 5000);
  }
}

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (options.body && !(options.body instanceof FormData) && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  if (state.token) {
    headers["Authorization"] = `Bearer ${state.token}`;
  }
  const resp = await fetch(path, { ...options, headers });
  let data = null;
  const ct = resp.headers.get("content-type") || "";
  if (ct.includes("application/json")) {
    data = await resp.json();
  } else {
    data = await resp.text();
  }
  if (!resp.ok) {
    const detail = (data && data.detail) || (typeof data === "string" ? data : `HTTP ${resp.status}`);
    throw new Error(detail);
  }
  return data;
}

function eligibilityBadge(status, isExpired) {
  if (isExpired) {
    return el("span", { className: "badge badge-expired", textContent: "Expired" });
  }
  const map = {
    eligible: ["badge-eligible", "Eligible"],
    likely_eligible: ["badge-likely", "Likely Eligible"],
    eligibility_uncertain: ["badge-uncertain", "Eligibility Uncertain"],
    insufficient_information: ["badge-insufficient", "Insufficient Info"],
    ineligible: ["badge-ineligible", "Ineligible"],
  };
  const [cls, label] = map[status] || ["badge-neutral", status || "Unknown"];
  return el("span", { className: `badge ${cls}`, textContent: label });
}

function fundingBadge(cat, stipend, currency) {
  const label = stipend ? `Funding ${cat} (${stipend} ${currency || ""}/mo)` : `Funding ${cat}`;
  return el("span", { className: "badge badge-neutral", textContent: label });
}

function switchTab(tabName) {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tabName);
  });
  document.querySelectorAll(".panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `tab-${tabName}`);
  });
  if (tabName === "supervisors") loadLabsAndProfessors();
  if (tabName === "profile" && state.user) loadProfile();
  if (tabName === "applications" && state.user) loadApplications();
}

function setAuthUI() {
  const userPill = document.getElementById("auth-user-pill");
  const btnOpen = document.getElementById("btn-open-auth");
  const btnOut = document.getElementById("btn-logout");
  if (state.user) {
    userPill.textContent = `${state.user.full_name || state.user.email} (${state.user.role})`;
    btnOpen.classList.add("hidden");
    btnOut.classList.remove("hidden");
  } else {
    userPill.textContent = "Guest mode";
    btnOpen.classList.remove("hidden");
    btnOut.classList.add("hidden");
  }
}

async function loadStatsAndConfig() {
  try {
    const [opps, labs, profs, discData] = await Promise.all([
      api("/opportunities?limit=200"),
      api("/laboratories?limit=200"),
      api("/professors?limit=200"),
      api("/disciplines"),
    ]);
    document.getElementById("db-stats-pill").textContent =
      `${opps.length} opportunities | ${labs.length} labs | ${profs.length} supervisors`;
    const select = document.getElementById("filter-discipline");
    state.disciplines = discData.disciplines || [];
    select.innerHTML = "";
    select.appendChild(el("option", { value: "", textContent: "All disciplines" }));
    for (const d of state.disciplines) {
      select.appendChild(el("option", { value: d.name, textContent: d.name }));
    }
  } catch (err) {
    showBanner(`Could not load initial metadata: ${err.message}`, "error");
  }
}

async function loadOpportunities() {
  const container = document.getElementById("opportunities-list");
  container.textContent = "Loading opportunities from RII database...";
  const params = new URLSearchParams();
  const disc = document.getElementById("filter-discipline").value;
  const region = document.getElementById("filter-region").value;
  const funding = document.getElementById("filter-funding").value;
  const intl = document.getElementById("filter-intl").value;
  const incExp = document.getElementById("filter-expired").value;
  if (disc) params.set("discipline", disc);
  if (region) params.set("region", region);
  if (funding) params.set("funding_category", funding);
  if (intl === "true") params.set("international_only", "true");
  params.set("include_expired", incExp);
  params.set("limit", "100");

  try {
    const opps = await api(`/opportunities?${params.toString()}`);
    container.innerHTML = "";
    if (!opps.length) {
      container.appendChild(el("div", { className: "card muted", textContent: "No opportunities match the selected filters." }));
      return;
    }
    for (const o of opps) {
      const chips = el("div", { className: "chips" });
      for (const d of o.disciplines || [o.discipline]) {
        chips.appendChild(el("span", { className: "chip", textContent: d }));
      }
      if (o.open_to_international === true) {
        chips.appendChild(el("span", { className: "chip", textContent: "International Eligible" }));
      }
      if (o.application_deadline) {
        chips.appendChild(el("span", { className: "chip", textContent: `Deadline: ${o.application_deadline}` }));
      }
      if (o.laboratory_name) {
        chips.appendChild(el("span", { className: "chip", textContent: `Lab: ${o.laboratory_name}` }));
      }
      if (o.supervisor_name) {
        chips.appendChild(el("span", { className: "chip", textContent: `Supervisor: ${o.supervisor_name}` }));
      }

      const actions = el("div", { className: "actions-row" }, [
        el("button", {
          className: "btn btn-secondary btn-sm",
          textContent: "View Details & Provenance",
          onClick: () => openOpportunityDetail(o.id),
        }),
        el("button", {
          className: "btn btn-primary btn-sm",
          textContent: "Save / Track Application",
          onClick: () => trackApplication(o.id, "researching"),
        }),
        o.official_url
          ? el("a", {
              className: "btn btn-secondary btn-sm",
              href: o.official_url,
              target: "_blank",
              rel: "noopener noreferrer",
              textContent: "Official Site ↗",
            })
          : null,
      ]);

      const card = el("div", { className: "card" }, [
        el("div", { className: "opp-header" }, [
          el("div", {}, [
            el("h3", { className: "opp-title", textContent: o.title }),
            el("div", {
              className: "muted",
              textContent: [o.institution_name, o.country, o.region].filter(Boolean).join(" • ") || "Research Programme",
            }),
          ]),
          el("div", { style: "display:flex;gap:0.4rem;flex-wrap:wrap" }, [
            o.is_expired ? el("span", { className: "badge badge-expired", textContent: "Expired" }) : null,
            fundingBadge(o.funding_category, o.monthly_stipend, o.currency),
          ]),
        ]),
        chips,
        o.required_skills && o.required_skills.length
          ? el("div", { className: "muted", textContent: `Skills: ${o.required_skills.join(", ")}` })
          : null,
        actions,
      ]);
      container.appendChild(card);
    }
  } catch (err) {
    container.innerHTML = "";
    showBanner(`Failed to load opportunities: ${err.message}`, "error");
  }
}

async function openOpportunityDetail(opportunityId) {
  const modal = document.getElementById("detail-modal");
  const body = document.getElementById("detail-body");
  body.textContent = "Loading opportunity intelligence...";
  modal.classList.add("open");
  try {
    const d = await api(`/opportunities/${opportunityId}`);
    document.getElementById("detail-title").textContent = d.title;
    body.innerHTML = "";

    const meta = [
      d.institution_name,
      d.country,
      d.region,
      d.work_arrangement && d.work_arrangement !== "unknown" ? `Mode: ${d.work_arrangement}` : null,
      d.duration_text ? `Duration: ${d.duration_text}` : null,
    ].filter(Boolean).join(" • ");
    body.appendChild(el("p", { className: "muted", textContent: meta }));

    if (d.description) {
      body.appendChild(el("p", { textContent: d.description }));
    }

    const badges = el("div", { className: "chips" });
    if (d.is_expired) badges.appendChild(el("span", { className: "badge badge-expired", textContent: "Expired / Closed" }));
    badges.appendChild(fundingBadge(d.funding_breakdown?.category || "G", d.funding_breakdown?.monthly_stipend, d.funding_breakdown?.currency));
    if (d.open_to_international === true) badges.appendChild(el("span", { className: "badge badge-eligible", textContent: "Open to International" }));
    if (d.open_to_international === false) badges.appendChild(el("span", { className: "badge badge-ineligible", textContent: "Domestic / Citizenship Restricted" }));
    if (d.undergraduate_eligible) badges.appendChild(el("span", { className: "chip", textContent: "Undergraduate Eligible" }));
    if (d.graduate_eligible) badges.appendChild(el("span", { className: "chip", textContent: "Graduate Eligible" }));
    body.appendChild(badges);

    const detailsList = el("ul", { style: "padding-left:1.2rem" });
    if (d.application_deadline) detailsList.appendChild(el("li", { textContent: `Deadline: ${d.application_deadline}` }));
    if (d.academic_requirements) detailsList.appendChild(el("li", { textContent: `Academic requirements: ${d.academic_requirements}` }));
    if (d.required_skills?.length) detailsList.appendChild(el("li", { textContent: `Required skills: ${d.required_skills.join(", ")}` }));
    if (d.required_documents?.length) detailsList.appendChild(el("li", { textContent: `Required documents: ${d.required_documents.join(", ")}` }));
    if (d.laboratory) detailsList.appendChild(el("li", { textContent: `Linked Lab: ${d.laboratory.name}` }));
    if (d.professor) detailsList.appendChild(el("li", { textContent: `Linked Supervisor: ${d.professor.full_name} (${d.professor.accepting_status})` }));
    if (d.application_instructions) detailsList.appendChild(el("li", { textContent: d.application_instructions }));
    body.appendChild(detailsList);

    if (d.source_urls?.length) {
      body.appendChild(el("h4", { style: "margin:0.8rem 0 0.3rem", textContent: "Source URLs" }));
      const ul = el("ul", { style: "padding-left:1.2rem" });
      for (const u of d.source_urls) {
        ul.appendChild(el("li", {}, [el("a", { href: u, target: "_blank", rel: "noopener noreferrer", textContent: u })]));
      }
      body.appendChild(ul);
    }

    if (d.evidence_provenance?.length) {
      body.appendChild(el("h4", { style: "margin:0.8rem 0 0.3rem", textContent: `Evidence Provenance (${d.evidence_provenance.length} records)` }));
      for (const ev of d.evidence_provenance.slice(0, 6)) {
        body.appendChild(el("div", {
          className: "chip",
          style: "display:block;margin-bottom:0.35rem",
          textContent: `[${ev.field_name}] ${ev.verification_status} (${ev.confidence_level}) — ${ev.supporting_text.slice(0, 140)}`,
        }));
      }
    }

    const actions = el("div", { className: "actions-row" }, [
      d.official_url
        ? el("a", { className: "btn btn-primary btn-sm", href: d.official_url, target: "_blank", rel: "noopener noreferrer", textContent: "Open Official Application Page ↗" })
        : null,
      el("button", { className: "btn btn-secondary btn-sm", textContent: "Mark as Applied", onClick: () => trackApplication(d.opportunity_id, "applied") }),
    ]);
    body.appendChild(actions);
  } catch (err) {
    body.textContent = `Error: ${err.message}`;
  }
}

async function runOpportunityMatches() {
  if (!state.user) {
    openAuthModal("login");
    showBanner("Please sign in to run personalised matching.", "info");
    return;
  }
  const container = document.getElementById("matches-list");
  container.textContent = "Running skill, eligibility, funding, and discipline matching against stored database...";
  const includeExpired = document.getElementById("match-include-expired").value === "true";
  try {
    const res = await api(`/users/${state.user.id}/matches/run`, {
      method: "POST",
      body: JSON.stringify({ include_expired: includeExpired, prioritize_eligible: true, limit: 50 }),
    });
    container.innerHTML = "";
    const results = res.matches || [];
    if (!results.length) {
      container.appendChild(el("div", { className: "card muted", textContent: "No matching opportunities found. Try updating your Student Profile or including all opportunities." }));
      return;
    }
    for (const m of results) {
      const opp = m.opportunity || {};
      const elig = m.eligibility || {};
      const scores = m.scores || {};
      const gaps = m.skill_gaps || {};
      const explanationsObj = m.explanations || {};

      const expList = el("ul", { style: "margin:0.45rem 0;padding-left:1.2rem" });
      for (const k of ["overall", "eligibility", "technical_skills", "research_alignment", "funding_compatibility"]) {
        if (explanationsObj[k]) {
          expList.appendChild(el("li", { textContent: explanationsObj[k] }));
        }
      }

      const missingSkills = gaps.missing_technical_skills || [];
      const dimKeys = [
        ["academic_compatibility", "Academic"],
        ["research_alignment", "Research"],
        ["technical_skills", "Skills"],
        ["funding_compatibility", "Funding"],
        ["geographic_compatibility", "Geography"],
        ["supervisor_alignment", "Supervisor"],
      ];
      const dimSummary = dimKeys
        .filter(([k]) => scores[k] !== undefined)
        .map(([k, label]) => `${label}: ${Math.round(scores[k])}%`)
        .join(" | ");

      const card = el("div", { className: "card" }, [
        el("div", { className: "opp-header" }, [
          el("div", {}, [
            el("h3", { className: "opp-title", textContent: opp.title || `Opportunity #${m.opportunity_id}` }),
            el("div", {
              className: "muted",
              textContent: [opp.institution_name, opp.country, opp.application_deadline ? `Deadline: ${opp.application_deadline}` : null]
                .filter(Boolean)
                .join(" • "),
            }),
          ]),
          el("div", { className: "score-box" }, [
            el("div", { className: "score-num", textContent: `${Math.round(scores.overall_score || 0)}%` }),
            eligibilityBadge(elig.status, elig.is_expired),
          ]),
        ]),
        el("div", { className: "muted", style: "margin-top:0.35rem", textContent: dimSummary }),
        expList,
        missingSkills.length
          ? el("div", { className: "muted", style: "color:var(--warn)", textContent: `Skill gaps: ${missingSkills.join(", ")}` })
          : el("div", { className: "muted", style: "color:var(--success)", textContent: "No missing documented technical skills." }),
        el("div", { className: "actions-row" }, [
          el("button", { className: "btn btn-secondary btn-sm", textContent: "View Details", onClick: () => openOpportunityDetail(m.opportunity_id) }),
          el("button", { className: "btn btn-primary btn-sm", textContent: "Save / Apply", onClick: () => trackApplication(m.opportunity_id, "applied") }),
          opp.official_url
            ? el("a", { className: "btn btn-secondary btn-sm", href: opp.official_url, target: "_blank", rel: "noopener noreferrer", textContent: "Official Link ↗" })
            : null,
        ]),
      ]);
      container.appendChild(card);
    }
  } catch (err) {
    container.innerHTML = "";
    showBanner(`Matching failed: ${err.message}`, "error");
  }
}

async function runSupervisorMatches() {
  if (!state.user) {
    openAuthModal("login");
    return;
  }
  const container = document.getElementById("supervisor-matches-list");
  container.textContent = "Matching supervisors and laboratories...";
  try {
    const res = await api(`/users/${state.user.id}/supervisor-matches/run`, { method: "POST" });
    container.innerHTML = "";
    const results = res.matches || [];
    if (!results.length) {
      container.appendChild(el("div", { className: "card muted", textContent: "No supervisor or lab alignment records found yet." }));
      return;
    }
    container.appendChild(el("h3", { textContent: "Matched Supervisors & Laboratories" }));
    for (const s of results) {
      container.appendChild(el("div", { className: "card" }, [
        el("div", { className: "opp-header" }, [
          el("div", {}, [
            el("strong", { textContent: s.name || s.full_name || "Research Lab / Supervisor" }),
            el("div", { className: "muted", textContent: [s.institution_name, s.accepting_evidence_status].filter(Boolean).join(" • ") }),
          ]),
          el("div", { className: "score-num", textContent: `${Math.round(s.alignment_score || 0)}%` }),
        ]),
        el("p", { style: "margin:0.4rem 0 0", textContent: s.explanation || "" }),
      ]));
    }
  } catch (err) {
    container.innerHTML = "";
    showBanner(`Supervisor matching failed: ${err.message}`, "error");
  }
}

async function loadLabsAndProfessors() {
  const labsBox = document.getElementById("labs-list");
  const profsBox = document.getElementById("professors-list");
  labsBox.textContent = "Loading laboratories...";
  profsBox.textContent = "Loading supervisors...";
  try {
    const [labs, profs] = await Promise.all([api("/laboratories"), api("/professors")]);
    labsBox.innerHTML = "";
    if (!labs.length) {
      labsBox.appendChild(el("div", { className: "card muted", textContent: "No laboratories recorded yet." }));
    } else {
      for (const lab of labs) {
        labsBox.appendChild(el("div", { className: "card" }, [
          el("strong", { textContent: lab.name }),
          el("div", { className: "muted", textContent: [lab.institution_name, `${lab.opportunity_count} linked opp(s)`].filter(Boolean).join(" • ") }),
          lab.research_areas?.length ? el("div", { className: "muted", textContent: `Areas: ${lab.research_areas.slice(0, 4).join(", ")}` }) : null,
          lab.website ? el("div", { className: "actions-row" }, [el("a", { className: "btn btn-secondary btn-sm", href: lab.website, target: "_blank", rel: "noopener noreferrer", textContent: "Lab Website ↗" })]) : null,
        ]));
      }
    }

    profsBox.innerHTML = "";
    if (!profs.length) {
      profsBox.appendChild(el("div", { className: "card muted", textContent: "No supervisors extracted yet." }));
    } else {
      for (const p of profs) {
        profsBox.appendChild(el("div", { className: "card" }, [
          el("strong", { textContent: p.full_name }),
          el("div", { className: "muted", textContent: [p.institution_name, p.laboratory_name, `Status: ${p.accepting_status}`].filter(Boolean).join(" • ") }),
          p.research_areas?.length ? el("div", { className: "muted", textContent: `Areas: ${p.research_areas.slice(0, 4).join(", ")}` }) : null,
          p.lab_website ? el("div", { className: "actions-row" }, [el("a", { className: "btn btn-secondary btn-sm", href: p.lab_website, target: "_blank", rel: "noopener noreferrer", textContent: "Official Page ↗" })]) : null,
        ]));
      }
    }
  } catch (err) {
    showBanner(`Failed to load labs/supervisors: ${err.message}`, "error");
  }
}

function splitCsv(val) {
  return val.split(",").map((s) => s.trim()).filter(Boolean);
}

async function loadProfile() {
  if (!state.user) return;
  try {
    const p = await api(`/users/${state.user.id}/profile`);
    const basic = p.basic_information || {};
    const acad = p.academic_background || {};
    const tech = p.technical_competency || {};
    const interests = p.research_interests || {};

    document.getElementById("prof-full-name").value = basic.full_name || "";
    document.getElementById("prof-level").value = basic.educational_level || "undergraduate";
    document.getElementById("prof-university").value = basic.university || "";
    document.getElementById("prof-degree").value = basic.degree || "";
    document.getElementById("prof-gpa").value = acad.gpa || "";
    document.getElementById("prof-grad-year").value = basic.expected_graduation_year || "";
    document.getElementById("prof-country").value = basic.country_of_residence || "";
    document.getElementById("prof-nationality").value = basic.nationality || "";
    document.getElementById("prof-disciplines").value = (interests.disciplines_of_interest || []).join(", ");
    const allSkills = [
      ...(tech.programming_languages || []),
      ...(tech.engineering_software || []),
      ...(tech.other_capabilities || []),
    ];
    document.getElementById("prof-skills").value = [...new Set(allSkills)].join(", ");
    document.getElementById("prof-topics").value = (interests.research_topics || []).join(", ");

    const ready = await api(`/users/${state.user.id}/matching-readiness`).catch(() => null);
    if (ready && ready.geographic_preferences) {
      document.getElementById("prof-regions").value = (ready.geographic_preferences.preferred_regions || []).join(", ");
    }
    const pct = p.profile_completion_pct != null ? Math.round(p.profile_completion_pct) : 0;
    document.getElementById("profile-readiness-box").textContent =
      `Profile completeness: ${pct}% | Standardized skills: ${(tech.standardized_skills || []).length}`;
  } catch (err) {
    showBanner(`Could not load profile: ${err.message}`, "error");
  }
}

async function saveProfile(evt) {
  evt.preventDefault();
  if (!state.user) {
    openAuthModal("login");
    return;
  }
  const gradRaw = document.getElementById("prof-grad-year").value.trim();
  const payload = {
    full_name: document.getElementById("prof-full-name").value.trim(),
    educational_level: document.getElementById("prof-level").value,
    institution: document.getElementById("prof-university").value.trim() || null,
    degree: document.getElementById("prof-degree").value.trim() || null,
    gpa: document.getElementById("prof-gpa").value.trim() || null,
    expected_graduation_year: gradRaw ? parseInt(gradRaw, 10) : null,
    country_of_residence: document.getElementById("prof-country").value.trim() || null,
    nationality: document.getElementById("prof-nationality").value.trim() || null,
    disciplines_of_interest: splitCsv(document.getElementById("prof-disciplines").value),
    programming_languages: splitCsv(document.getElementById("prof-skills").value),
    research_topics: splitCsv(document.getElementById("prof-topics").value),
    preferred_regions: splitCsv(document.getElementById("prof-regions").value),
    career_target: document.getElementById("prof-career-target").value,
  };
  try {
    await api(`/users/${state.user.id}/profile`, { method: "PATCH", body: JSON.stringify(payload) });
    showBanner("Student profile saved. You can now run Personalised Matching.", "success");
    await loadProfile();
  } catch (err) {
    showBanner(`Profile update failed: ${err.message}`, "error");
  }
}

async function uploadCV() {
  if (!state.user) {
    openAuthModal("login");
    return;
  }
  const input = document.getElementById("cv-file-input");
  const file = input.files && input.files[0];
  if (!file) {
    showBanner("Select a CV file first.", "error");
    return;
  }
  const out = document.getElementById("cv-upload-result");
  out.textContent = "Uploading and parsing CV...";
  try {
    const buf = await file.arrayBuffer();
    const bytes = new Uint8Array(buf);
    let binary = "";
    for (let i = 0; i < bytes.byteLength; i += 1) {
      binary += String.fromCharCode(bytes[i]);
    }
    const b64 = btoa(binary);
    const res = await api(`/users/${state.user.id}/documents/upload`, {
      method: "POST",
      body: JSON.stringify({ filename: file.name, document_type: "cv", content_base64: b64 }),
    });
    out.textContent = `Parsed '${res.filename}' (${res.extraction_status}). Profile refreshed.`;
    await loadProfile();
  } catch (err) {
    out.textContent = `CV upload failed: ${err.message}`;
  }
}

async function trackApplication(opportunityId, statusValue) {
  if (!state.user) {
    openAuthModal("login");
    showBanner("Sign in to save or track applications.", "info");
    return;
  }
  try {
    const res = await api(`/users/${state.user.id}/applications`, {
      method: "POST",
      body: JSON.stringify({ opportunity_id: opportunityId, status: statusValue }),
    });
    showBanner(`Tracked '${res.programme_name}' (${res.status}).`, "success");
    loadApplications();
  } catch (err) {
    showBanner(`Could not track application: ${err.message}`, "error");
  }
}

async function loadApplications() {
  if (!state.user) return;
  const container = document.getElementById("applications-list");
  container.textContent = "Loading applications...";
  try {
    const apps = await api(`/users/${state.user.id}/applications`);
    container.innerHTML = "";
    if (!apps.length) {
      container.appendChild(el("div", { className: "card muted", textContent: "No tracked applications yet." }));
      return;
    }
    for (const a of apps) {
      const sel = el("select", { style: "width:auto" }, [
        "discovered", "researching", "eligible", "preparing", "contacted", "applied", "interviewing", "accepted", "rejected", "withdrawn",
      ].map((st) => {
        const opt = el("option", { value: st, textContent: st });
        if (st === a.status) opt.selected = true;
        return opt;
      }));
      sel.addEventListener("change", async () => {
        try {
          await api(`/users/${state.user.id}/applications/${a.id}`, {
            method: "PATCH",
            body: JSON.stringify({ status: sel.value }),
          });
          showBanner(`Updated status to '${sel.value}'.`, "success");
        } catch (err) {
          showBanner(`Update failed: ${err.message}`, "error");
        }
      });

      container.appendChild(el("div", { className: "card" }, [
        el("div", { className: "opp-header" }, [
          el("div", {}, [
            el("strong", { textContent: a.programme_name }),
            el("div", { className: "muted", textContent: [a.institution_name, a.deadline ? `Deadline: ${a.deadline}` : null, a.funding_summary].filter(Boolean).join(" • ") }),
          ]),
          sel,
        ]),
        a.opportunity_url
          ? el("div", { className: "actions-row" }, [el("a", { className: "btn btn-secondary btn-sm", href: a.opportunity_url, target: "_blank", rel: "noopener noreferrer", textContent: "Application Portal ↗" })])
          : null,
      ]));
    }
  } catch (err) {
    container.innerHTML = "";
    showBanner(`Failed to load applications: ${err.message}`, "error");
  }
}

function openAuthModal(mode = "login") {
  state.authMode = mode;
  document.getElementById("register-only-fields").classList.toggle("hidden", mode === "login");
  document.getElementById("btn-auth-submit").textContent = mode === "login" ? "Sign In" : "Create Account";
  document.getElementById("btn-mode-login").className = `btn btn-sm ${mode === "login" ? "btn-primary" : "btn-secondary"}`;
  document.getElementById("btn-mode-register").className = `btn btn-sm ${mode === "register" ? "btn-primary" : "btn-secondary"}`;
  document.getElementById("auth-error").textContent = "";
  document.getElementById("auth-modal").classList.add("open");
}

async function handleAuthSubmit(evt) {
  evt.preventDefault();
  const errBox = document.getElementById("auth-error");
  errBox.textContent = "";
  const email = document.getElementById("auth-email").value.trim();
  const password = document.getElementById("auth-password").value;
  try {
    let res;
    if (state.authMode === "register") {
      res = await api("/auth/register", {
        method: "POST",
        body: JSON.stringify({
          email,
          password,
          full_name: document.getElementById("auth-name").value.trim() || "Student",
          educational_level: document.getElementById("auth-level").value,
        }),
      });
    } else {
      res = await api("/auth/login", { method: "POST", body: JSON.stringify({ email, password }) });
    }
    state.token = res.access_token;
    state.user = res.user;
    sessionStorage.setItem("rii_token", state.token);
    setAuthUI();
    document.getElementById("auth-modal").classList.remove("open");
    showBanner(`Welcome, ${state.user.full_name || state.user.email}!`, "success");
    await loadProfile();
  } catch (err) {
    errBox.textContent = err.message;
  }
}

async function restoreSession() {
  if (!state.token) {
    setAuthUI();
    return;
  }
  try {
    state.user = await api("/auth/me");
  } catch {
    state.token = "";
    state.user = null;
    sessionStorage.removeItem("rii_token");
  }
  setAuthUI();
}

document.addEventListener("DOMContentLoaded", async () => {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
  document.getElementById("btn-apply-opp-filters").addEventListener("click", loadOpportunities);
  document.getElementById("btn-run-matches").addEventListener("click", runOpportunityMatches);
  document.getElementById("btn-run-sup-matches").addEventListener("click", runSupervisorMatches);
  document.getElementById("btn-open-auth").addEventListener("click", () => openAuthModal("login"));
  document.getElementById("btn-close-auth").addEventListener("click", () => document.getElementById("auth-modal").classList.remove("open"));
  document.getElementById("btn-mode-login").addEventListener("click", () => openAuthModal("login"));
  document.getElementById("btn-mode-register").addEventListener("click", () => openAuthModal("register"));
  document.getElementById("auth-form").addEventListener("submit", handleAuthSubmit);
  document.getElementById("btn-logout").addEventListener("click", async () => {
    try { await api("/auth/logout", { method: "POST" }); } catch {}
    state.token = "";
    state.user = null;
    sessionStorage.removeItem("rii_token");
    setAuthUI();
    showBanner("Signed out.", "info");
  });
  document.getElementById("btn-close-detail").addEventListener("click", () => document.getElementById("detail-modal").classList.remove("open"));
  document.getElementById("profile-form").addEventListener("submit", saveProfile);
  document.getElementById("btn-upload-cv").addEventListener("click", uploadCV);
  document.getElementById("btn-refresh-apps").addEventListener("click", loadApplications);
  document.getElementById("btn-export-data").addEventListener("click", async () => {
    if (!state.user) return openAuthModal("login");
    const pre = document.getElementById("export-preview");
    const data = await api(`/users/${state.user.id}/export`);
    pre.textContent = JSON.stringify(data, null, 2);
    pre.classList.remove("hidden");
  });

  await restoreSession();
  await loadStatsAndConfig();
  await loadOpportunities();
});
