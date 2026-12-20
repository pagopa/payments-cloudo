package lint

import (
	"strings"
	"testing"
)

const goodSchema = `
- partition_key: generic
  entity:
    - id: 000-1
      name: pippo
      runbook: check.sh
      worker: generic
      oncall: true
      require_approval: "false"
`

const goodSchedule = `
default:
  partition_key: Schedule
  entity:
    - name: Cache
      cron: "0 */5 * * * *"
      runbook: x.sh
      severity: Sev2
`

func messages(p []Problem) string {
	var s []string
	for _, x := range p {
		s = append(s, x.String())
	}
	return strings.Join(s, "\n")
}

func TestGoodDocumentsPass(t *testing.T) {
	if p := Check([]byte(goodSchema), Schemas); len(p) != 0 {
		t.Fatalf("schema: %s", messages(p))
	}
	if p := Check([]byte(goodSchedule), Schedules); len(p) != 0 {
		t.Fatalf("schedule: %s", messages(p))
	}
}

func TestDetectSchedules(t *testing.T) {
	if Detect([]byte(goodSchedule)) != Schedules || Detect([]byte(goodSchema)) != Schemas {
		t.Fatal("wrong detection")
	}
}

func TestSchemaProblems(t *testing.T) {
	bad := `
- partition_key: generic
  extra: 1
  entity:
    - id: ""
      name: a
      runbook: x.sh
      worker: generic
      oncall: maybe
      surprise: 1
`
	got := messages(Check([]byte(bad), Schemas))
	for _, want := range []string{
		`unknown key "extra"`,
		`unknown key "surprise"`,
		"id is required",
		"oncall must be true or false",
	} {
		if !strings.Contains(got, want) {
			t.Errorf("missing %q in:\n%s", want, got)
		}
	}
}

func TestScheduleProblems(t *testing.T) {
	bad := `
g:
  partition_key: Schedule
  entity:
    - name: a
      cron: "* * * * *"
      runbook: x.sh
      severity: High
`
	got := messages(Check([]byte(bad), Schedules))
	if !strings.Contains(got, "cron must have 6 fields") || !strings.Contains(got, "severity must be one of") {
		t.Fatalf("unexpected: %s", got)
	}
}

func TestJSONIsAccepted(t *testing.T) {
	js := `[{"partition_key":"g","entity":[{"id":"1","name":"n","runbook":"r.sh","worker":"w"}]}]`
	if p := Check([]byte(js), Schemas); len(p) != 0 {
		t.Fatalf("%s", messages(p))
	}
}

func TestNotADocument(t *testing.T) {
	if p := Check([]byte("just a string"), Schemas); len(p) != 1 {
		t.Fatalf("%v", p)
	}
}
