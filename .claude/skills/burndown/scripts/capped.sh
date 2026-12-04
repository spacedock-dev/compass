#!/bin/bash
# Usage: capped.sh <seconds> <command> [args...]
# Runs the command in its own process group and kills the group at the deadline (exit 124).
# CAPPED_EXIT_FILE, when set, receives one JSON line: status, reason (exit, timeout, signal,
# stopped) and end time, so a watcher can tell a timeout, a success and a crash apart.
set -eu
if [[ $# -lt 2 || ! $1 =~ ^[1-9][0-9]*$ || ! ${CAPPED_GRACE_SECONDS:-10} =~ ^[0-9]+$ ]]; then
  echo 'Usage: capped.sh <seconds> <command> [args...]' >&2
  exit 2
fi

exec perl -MPOSIX=setpgid -e '
  use strict;
  use warnings;
  my ($seconds, $grace, $exit_file) = splice @ARGV, 0, 3;
  sub record {
    my ($status, $reason) = @_;
    return unless length $exit_file;
    if (open(my $fh, ">", $exit_file)) {
      printf $fh "{\"status\": %d, \"reason\": \"%s\", \"end\": %d}\n", $status, $reason, time;
      close $fh;
    }
  }
  my $pid = fork();
  die "capped: fork: $!\n" unless defined $pid;
  if ($pid == 0) {
    setpgid(0, 0) == 0 or die "capped: setpgid: $!\n";
    exec { $ARGV[0] } @ARGV or exit 127;
  }
  # Establish the group in either process, even if the child has yet to run.
  setpgid($pid, $pid);
  sub stop_group {
    my ($status, $reason) = @_;
    alarm 0;
    local $SIG{TERM} = "IGNORE";
    local $SIG{INT} = "IGNORE";
    kill "TERM", -$pid;
    sleep $grace if kill 0, -$pid;
    kill "KILL", -$pid;
    waitpid($pid, 0);
    record($status, $reason);
    exit $status;
  }
  $SIG{ALRM} = sub { print STDERR "capped: time limit reached after $seconds s\n"; stop_group(124, "timeout") };
  $SIG{TERM} = sub { stop_group(143, "stopped") };
  $SIG{INT} = sub { stop_group(130, "stopped") };
  alarm $seconds;
  waitpid($pid, 0) == $pid or die "capped: waitpid: $!\n";
  my $status = $?;
  alarm 0;
  if ($status & 127) {
    record(128 + ($status & 127), "signal");
    exit(128 + ($status & 127));
  }
  record($status >> 8, "exit");
  exit($status >> 8);
' "$1" "${CAPPED_GRACE_SECONDS:-10}" "${CAPPED_EXIT_FILE:-}" "${@:2}"
