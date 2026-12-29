"""Start the first task and say where it stands and what happened.

The starter submits one ordinary background job and remembers its id in
``start.json``.  The reader turns the job's recorded state, task records and
audit log into plain screen data: five stages for the current try and, once
the job has ended, the outcome with every check that sent work back, whether
the work was merged and the change as a diff.

Everything is read from what snodo already records.  Missing or half-written
records are skipped, never guessed.  No function prints, and results carry no
prompt text, key or absolute path.

The getting-started guide no longer runs a task itself, so the module keeps
only this note: the three screen words a stage may show, the five stages from
checks before coding through merging, and the rule that a second start while
the remembered job is still running is refused with the running job's id.
Nothing is printed.  The note records what the retired screen promised; it
holds no code and nothing imports it.
"""
