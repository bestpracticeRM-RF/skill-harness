//go:build unix

package main

import (
	"os/signal"
	"syscall"
)

func prepareMatchOutput() {
	signal.Ignore(syscall.SIGPIPE)
}
