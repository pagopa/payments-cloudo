package cmd

import (
	"fmt"

	"github.com/pagopa/payments-cloudo/src/cli/internal/config"
	"github.com/pagopa/payments-cloudo/src/cli/internal/ui"
	"github.com/spf13/cobra"
)

func newProfileCmd() *cobra.Command {
	c := &cobra.Command{
		Use:   "profile",
		Short: "Manage the saved orchestrator endpoints (dev, prod...)",
	}

	c.AddCommand(&cobra.Command{
		Use:   "list",
		Short: "List the profiles",
		Args:  cobra.NoArgs,
		RunE: func(cmd *cobra.Command, _ []string) error {
			f, err := config.LoadFile()
			if err != nil {
				return err
			}
			u := ui.New(cmd.OutOrStdout())
			if len(f.Profiles) == 0 {
				u.Info("no profiles yet")
				u.Hint("run `cloudo login --profile <name> --url <orchestrator> --token cloudo_...`")
				return nil
			}
			for _, name := range f.Names() {
				marker := " "
				if name == f.Current {
					marker = "*"
				}
				fmt.Fprintf(cmd.OutOrStdout(), "  %s %-14s %s\n", marker, name, f.Profiles[name].URL)
			}
			return nil
		},
	})

	c.AddCommand(&cobra.Command{
		Use:   "use <name>",
		Short: "Make a profile the current one",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			f, err := config.LoadFile()
			if err != nil {
				return err
			}
			if err := f.Use(args[0]); err != nil {
				return err
			}
			if err := f.Save(); err != nil {
				return err
			}
			ui.New(cmd.OutOrStdout()).OK("current profile: %s (%s)", args[0], f.Profiles[args[0]].URL)
			return nil
		},
	})

	c.AddCommand(&cobra.Command{
		Use:   "rm <name>",
		Short: "Delete a profile",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			f, err := config.LoadFile()
			if err != nil {
				return err
			}
			if err := f.Remove(args[0]); err != nil {
				return err
			}
			if err := f.Save(); err != nil {
				return err
			}
			u := ui.New(cmd.OutOrStdout())
			u.OK("removed profile %s", args[0])
			if f.Current != "" {
				u.KV("current", f.Current)
			}
			return nil
		},
	})
	return c
}
