#!/bin/bash
# Usage: capped.sh <seconds> <command> [args...]
# Runs the command in its own process group and, at the deadline (exit 124) or on TERM or INT,
# kills that group and every process descended from the command, including any that left the
# group: a test runner that starts its child in a new session, or a sandbox that refuses setpgid.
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
    # Best effort: where setpgid is refused, the walk in stop_group still finds the command.
    setpgid(0, 0);
    exec { $ARGV[0] } @ARGV or exit 127;
  }
  # Establish the group in either process, even if the child has yet to run.
  setpgid($pid, $pid);
  # The command and its descendants as [pid, pgid] pairs, walked from the parent links ps prints.
  # A process whose parent has already exited hangs off init and cannot be found this way.
  sub tree {
    my (%children, %pgid);
    open(my $ps, "-|", "ps", "-A", "-o", "pid=", "-o", "ppid=", "-o", "pgid=") or return ();
    while (my $line = <$ps>) {
      my ($p, $pp, $g) = split " ", $line;
      next unless defined $g;
      push @{ $children{$pp} }, $p;
      $pgid{$p} = $g;
    }
    close $ps;
    my (@stack, %seen) = ($pid);
    while (@stack) {
      my $p = pop @stack;
      next if $seen{$p}++;
      push @stack, @{ $children{$p} || [] };
    }
    return map { [$_, $pgid{$_} // 0] } grep { exists $pgid{$_} } keys %seen;
  }
  my $own_group = getpgrp();
  sub signal_tree {
    my ($sig, @procs) = @_;
    kill $sig, -$pid;
    for my $proc (@procs) {
      my ($p, $g) = @$proc;
      kill $sig, -$g if $g == $p && $g > 1 && $g != $own_group;
      kill $sig, $p;
    }
  }
  sub stop_group {
    my ($status, $reason) = @_;
    alarm 0;
    local $SIG{TERM} = "IGNORE";
    local $SIG{INT} = "IGNORE";
    # Freeze what the walk finds before walking again, so a process cannot fork or exit unseen
    # between the walk and the kill.
    my %found;
    for my $round (1 .. 3) {
      my @new = grep { !$found{ $_->[0] } } tree();
      last unless @new;
      $found{ $_->[0] } = $_ for @new;
      signal_tree("STOP", @new);
    }
    my @procs = values %found;
    signal_tree("TERM", @procs);
    signal_tree("CONT", @procs);
    sleep $grace if kill 0, -$pid or grep { kill 0, $_->[0] } @procs;
    signal_tree("KILL", @procs);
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
