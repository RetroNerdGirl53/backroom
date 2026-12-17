CC ?= gcc
CFLAGS ?= -std=gnu99 -Wall -Wextra -O2
DJGPP ?= i586-pc-msdosdjgpp-gcc

.PHONY: linux dos clean

linux: backroom

backroom: backroom.c
	$(CC) $(CFLAGS) -o backroom backroom.c

dos: BACKROOM.EXE

BACKROOM.EXE: backroom.c
	$(DJGPP) -std=gnu99 -O2 -Wall -o BACKROOM.EXE backroom.c

clean:
	rm -f backroom BACKROOM.EXE
