/* SPDX-License-Identifier: BSD-2-Clause */
/*
 * /sbin/launchd for XNU/wasm: a tiny init.  Makes the console the
 * controlling terminal, runs /etc/rc if there is one, then keeps a login
 * shell (/bin/zsh -l) running on it.
 */
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

static void console(void)
{
	int fd = open("/dev/console", O_RDWR | O_NOCTTY);
	if (fd < 0) return;
	setsid();
	ioctl(fd, TIOCSCTTY, 0);
	dup2(fd, 0); dup2(fd, 1); dup2(fd, 2);
	if (fd > 2) close(fd);
}

static pid_t spawn(char *const argv[])
{
	pid_t pid = fork();
	if (pid == 0) {
		setsid();
		ioctl(0, TIOCSCTTY, 1);
		tcsetpgrp(0, getpid());
		signal(SIGINT, SIG_DFL); signal(SIGQUIT, SIG_DFL);
		signal(SIGTSTP, SIG_DFL); signal(SIGTTOU, SIG_DFL); signal(SIGTTIN, SIG_DFL);
		execv(argv[0], argv);
		fprintf(stderr, "init: %s: %s\n", argv[0], strerror(errno));
		_exit(127);
	}
	return pid;
}

int main(void)
{
	struct stat st;
	char *shell = "/bin/zsh";

	console();
	signal(SIGINT, SIG_IGN); signal(SIGQUIT, SIG_IGN);
	signal(SIGTSTP, SIG_IGN); signal(SIGTTOU, SIG_IGN); signal(SIGTTIN, SIG_IGN);
	setenv("PATH", "/bin:/usr/bin:/sbin:/usr/sbin", 1);
	setenv("HOME", "/root", 1);
	setenv("USER", "root", 1);
	setenv("LOGNAME", "root", 1);
	setenv("TERM", getenv("TERM") ? getenv("TERM") : "xterm-256color", 1);
	setenv("LANG", "C.UTF-8", 1);
	chdir("/root");

	if (stat("/etc/rc", &st) == 0) {
		char *rc[] = { "/bin/sh", "/etc/rc", 0 };
		pid_t p = spawn(rc);
		while (waitpid(p, 0, 0) < 0 && errno == EINTR) ;
	}
	if (stat(shell, &st) != 0) shell = "/bin/sh";
	setenv("SHELL", shell, 1);
	for (;;) {
		char *av[] = { shell, "-l", 0 };
		pid_t p = spawn(av);
		int status;
		pid_t w;
		while ((w = wait(&status)) != p)
			if (w < 0 && errno == ECHILD) break;
		printf("\r\n[init: %s exited, restarting]\r\n", shell);
		sleep(1);
	}
}
