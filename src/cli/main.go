// Command cloudo is the ClouDO developer CLI.
package main

import (
	"os"

	"github.com/pagopa/payments-cloudo/src/cli/internal/cmd"
)

func main() {
	os.Exit(cmd.Execute())
}
