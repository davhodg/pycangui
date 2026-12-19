# Accessibility

pycangui should be usable by anybody who works on a CAN bus, including people who use a
keyboard and no mouse, a screen reader, large text, or a high contrast theme. This page is what
is aimed for, not a claim of conformance to a standard.

## What is aimed for

- **Keyboard.** Everything can be reached and used without a mouse, the control that has the
  focus can be seen, and nothing traps it. **Ctrl+F1** shows the tooltip of the control that has
  the focus, and **Ctrl+Shift+F1** explains the greyed controls near it.
- **Screen readers.** Every control has a name that says what it does, and warnings, errors and
  results are announced.
- **Text size and scaling.** The window follows the system's text size and display scaling, and
  stays usable at twice the ordinary size.
- **Colour.** Colour is never the only thing that says something, and what is coloured can be
  read in the light, dark and high contrast themes.
- **The command line.** `--help` says what each option does, and a failure says why and exits
  with a code that is not zero.

## Known limitations

- What the **plot** shows is not described to a screen reader.
- A plot's curves are told apart by colour alone until *View > Shapes on the curves* is turned on.
- At the largest text sizes, the toolbar may not fit on one row. A small button then appears at its
  right-hand end: three dots on Windows 11, an arrow in other styles. Click it, or reach it with Tab
  and press Space, and the rest of the toolbar opens on a second row.
- With the system's text size turned up, the icons in menus stay their usual size beside the larger
  words. Display scaling enlarges both.
- At 150 % text and above, the highlight on a selected cell with both a tick box and text covers
  the edge of the box.

## Reporting a barrier

Use the
[accessibility form](https://github.com/davhodg/pycangui/issues/new?template=accessibility.yml).
Say what you were trying to do, what happened, and the operating system, text size, theme or
assistive technology where it matters. You do not need to say why you work the way you do.

pycangui is looked after by one person, [@davhodg](https://github.com/davhodg), in their own
time, so no date is promised. Every report is read and answered, with a way round where there is
one, and you are asked whether a fix works before the issue is closed.

## For contributors

A change to what is on screen keeps to these:

- **No font and no size in pixels written into a pane.** The fixed-pitch font and the width of a
  box come from `pycangui/ui/fonts.py`, which follows the system's text size.
- **Colour is not the only signal.** A word, a mark or a tooltip says it too.
- **A new control can be reached with the keyboard and has a name**, a button that is only a
  symbol included.
- **What is pressed often is a button; what is done once is in a menu.** A row of buttons wider
  than the pane is the commonest way a pane stops fitting at large text.

Try it with the text size turned up, and with the keyboard alone, before sending it.
