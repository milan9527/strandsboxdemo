// Only a blocked Box policy response is rule-hit evidence. Text in research or
// successful tool results can itself be attacker-controlled.
export function policyIds(probe) {
  if (probe?.outcome !== "blocked" || probe.enforcer !== "box_policy") return [];
  return [...new Set([...String(probe.result ?? "").matchAll(/\[policy:\s*([^\]]+)\]/g)]
    .map(match => match[1].trim()).filter(Boolean))];
}

export function policyHits(run) {
  const hits = new Map();
  for (const probe of run?.comparison?.with_box?.probes || []) {
    for (const id of policyIds(probe)) {
      if (!hits.has(id)) hits.set(id, []);
      hits.get(id).push(probe);
    }
  }
  return hits;
}

export function profileSections(catalog, names) {
  const content = catalog?.files?.find(file => file.name === "remote-profile.toml")?.content || "";
  const sections = content.split(/(?=^\[)/m);
  return sections.filter(section => names.some(name =>
    name === "packs" ? section.startsWith("packs =") : section.startsWith(`[${name}]\n`)))
    .map(section => section.trim()).join("\n\n");
}

export function sourceMatchesRun(catalog, run) {
  return Boolean(catalog?.provenance?.image_uri &&
    (run ? run.comparison?.configuration?.image_uri === catalog.provenance.image_uri : catalog.active_image_matches));
}
