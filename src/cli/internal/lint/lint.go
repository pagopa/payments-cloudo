// Package lint validates runbook schema and schedule YAML/JSON files.
//
// The rules mirror the Terraform validation in src/core/iac/variables.tf; keep them in sync.
package lint

import (
	"fmt"
	"sort"
	"strings"

	"gopkg.in/yaml.v3"
)

var (
	schemaKeys = set("id", "name", "description", "runbook", "run_args", "worker", "oncall", "enabled",
		"tags", "require_approval", "aks_login_required", "aks_cluster_name", "aks_resource_group",
		"aks_namespace", "group", "team")
	scheduleKeys = set("name", "cron", "runbook", "run_args", "queue", "worker_pool", "enabled",
		"oncall", "team", "severity")
	groupKeys = set("partition_key", "entity")
	severity  = set("Sev0", "Sev1", "Sev2", "Sev3", "Sev4")
)

func set(v ...string) map[string]bool {
	m := make(map[string]bool, len(v))
	for _, s := range v {
		m[s] = true
	}
	return m
}

// Kind of document being linted.
type Kind string

const (
	Schemas   Kind = "schemas"
	Schedules Kind = "schedules"
)

// Problem is one validation finding.
type Problem struct{ Path, Message string }

func (p Problem) String() string { return p.Path + ": " + p.Message }

// Detect guesses the document kind: any entity with a cron means schedules.
func Detect(data []byte) Kind {
	var doc any
	if yaml.Unmarshal(data, &doc) != nil {
		return Schemas
	}
	for _, g := range groups(doc) {
		for _, e := range entities(g.value) {
			if _, ok := e["cron"]; ok {
				return Schedules
			}
		}
	}
	return Schemas
}

type group struct {
	name  string
	value map[string]any
}

// groups accepts both documents: a list of groups (schemas) or a map name -> group (schedules).
func groups(doc any) []group {
	var out []group
	switch d := doc.(type) {
	case []any:
		for i, v := range d {
			if m, ok := v.(map[string]any); ok {
				out = append(out, group{fmt.Sprintf("[%d]", i), m})
			}
		}
	case map[string]any:
		names := make([]string, 0, len(d))
		for k := range d {
			names = append(names, k)
		}
		sort.Strings(names)
		for _, k := range names {
			if m, ok := d[k].(map[string]any); ok {
				out = append(out, group{k, m})
			}
		}
	}
	return out
}

func entities(g map[string]any) []map[string]any {
	list, _ := g["entity"].([]any)
	var out []map[string]any
	for _, v := range list {
		if m, ok := v.(map[string]any); ok {
			out = append(out, m)
		}
	}
	return out
}

func isBool(v any) bool {
	switch x := v.(type) {
	case bool:
		return true
	case string:
		l := strings.ToLower(x)
		return l == "true" || l == "false"
	}
	return false
}

func nonEmpty(v any) bool {
	s, ok := v.(string)
	return ok && strings.TrimSpace(s) != ""
}

func unknown(m map[string]any, allowed map[string]bool) []string {
	var bad []string
	for k := range m {
		if !allowed[k] {
			bad = append(bad, k)
		}
	}
	sort.Strings(bad)
	return bad
}

// Check validates the document. A document that is not YAML at all yields one problem.
func Check(data []byte, kind Kind) []Problem {
	var doc any
	if err := yaml.Unmarshal(data, &doc); err != nil {
		return []Problem{{"(file)", "invalid YAML: " + err.Error()}}
	}
	gs := groups(doc)
	if len(gs) == 0 {
		return []Problem{{"(file)", "expected a list (schemas) or a map (schedules) of groups with partition_key and entity"}}
	}

	allowed, required := schemaKeys, []string{"id", "name", "runbook", "worker"}
	boolFields := []string{"oncall", "require_approval", "aks_login_required"}
	if kind == Schedules {
		allowed, required = scheduleKeys, []string{"name", "cron", "runbook"}
		boolFields = []string{"enabled", "oncall"}
	}

	var out []Problem
	add := func(path, format string, a ...any) { out = append(out, Problem{path, fmt.Sprintf(format, a...)}) }

	for _, g := range gs {
		for _, k := range unknown(g.value, groupKeys) {
			add(g.name, "unknown key %q (allowed: partition_key, entity)", k)
		}
		if !nonEmpty(g.value["partition_key"]) {
			add(g.name, "partition_key is required")
		}
		ents := entities(g.value)
		if len(ents) == 0 {
			add(g.name, "entity must be a non-empty list")
		}
		for i, e := range ents {
			p := fmt.Sprintf("%s.entity[%d]", g.name, i)
			for _, k := range unknown(e, allowed) {
				add(p, "unknown key %q", k)
			}
			for _, k := range required {
				if !nonEmpty(e[k]) {
					add(p, "%s is required and must be a non-empty string", k)
				}
			}
			for _, k := range boolFields {
				if v, ok := e[k]; ok && !isBool(v) {
					add(p, "%s must be true or false", k)
				}
			}
			if kind == Schedules {
				if c, ok := e["cron"].(string); ok && len(strings.Fields(c)) != 6 {
					add(p, "cron must have 6 fields (sec min hour day month dow), got %q", c)
				}
				if s, ok := e["severity"].(string); ok && s != "" && !severity[s] {
					add(p, "severity must be one of Sev0..Sev4, got %q", s)
				}
			}
		}
	}
	return out
}
