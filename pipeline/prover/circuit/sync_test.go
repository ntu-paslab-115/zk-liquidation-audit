package circuit

import (
	"bytes"
	"go/ast"
	"go/format"
	"go/parser"
	"go/token"
	"testing"
)

// Member 3 owns the circuit. A copied definition keeps member 4's adapter out
// of their files; fail explicitly if that definition ever drifts after a merge.
func TestMember3CircuitUnchanged(t *testing.T) {
	declarations := func(path string) string {
		t.Helper()
		fs := token.NewFileSet()
		file, err := parser.ParseFile(fs, path, nil, 0)
		if err != nil {
			t.Fatal(err)
		}
		var result bytes.Buffer
		count := 0
		for _, declaration := range file.Decls {
			var selected ast.Node
			switch d := declaration.(type) {
			case *ast.GenDecl:
				for _, spec := range d.Specs {
					if typ, ok := spec.(*ast.TypeSpec); ok && (typ.Name.Name == "Account" || typ.Name.Name == "AuditCircuit") {
						selected = typ
					}
				}
			case *ast.FuncDecl:
				if d.Name.Name == "Define" && d.Recv != nil {
					selected = d
				}
			}
			if selected != nil {
				if err := format.Node(&result, fs, selected); err != nil {
					t.Fatal(err)
				}
				count++
			}
		}
		if count != 3 {
			t.Fatalf("%s: expected two types and Define, got %d", path, count)
		}
		// Ignore layout while retaining every token, field and arithmetic expression.
		return string(bytes.Join(bytes.Fields(result.Bytes()), []byte(" ")))
	}
	if declarations("circuit.go") != declarations("../../../prover/audit/main.go") {
		t.Fatal("member 3's circuit changed: review and sync pipeline/prover/circuit; do not change member 3's source")
	}
}
