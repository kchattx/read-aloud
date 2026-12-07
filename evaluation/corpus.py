"""Shareable, invented Readings and known spoken-variant controls."""

REFERENCE = 'Dr. Vela paid $12. The gate stayed open.'
CONTROLS = {
    'clean': 'Doctor Vela paid twelve dollars. The gate stayed open.',
    'omission': 'Doctor Vela paid twelve dollars. The gate open.',
    'insertion': 'Doctor Vela paid twelve dollars. The gate really stayed open.',
    'repetition': 'Doctor Vela paid twelve dollars. The gate stayed open. The gate stayed open.',
    'substitution': 'Doctor Vela paid twelve dollars. The gate stayed closed.',
    'truncation': 'Doctor Vela paid twelve dollars.',
}

SCENES = (
    'At dawn, Mira crossed the courtyard with a basket of folded maps. Nobody waved from the tower; it was too early for the windows to be open.',
    '“Not yet,” said Vela. The rain had softened the path, and the little cart could only roll as far as the bridge.',
    'Beside the bridge, Élodie found a brass key under a loose brick. She set it on the rail so that the keeper would notice it in the morning.',
    'The bell rang once. The bell rang once. Across the orchard a dog answered, and then the entire valley went quiet again.',
    'In the workshop, someone had left a note beside the lamp: the small gears fit the blue clock, and the large gears belong in the drawer.',
    'By sunset the clouds had lifted. A narrow line of gold rested on the roof, and the last ferry was already on its way home.',
)
READINGS = {
    'expansions': (REFERENCE,),
    'voice': SCENES,
    # Controlled length stress fixtures; repeated prose challenges ASR matching.
    'medium': SCENES * 6,
    'long': SCENES * 24,
}
