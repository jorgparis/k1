"""German translations of every story in story.py, as additional slots.

Each table mirrors the corresponding original beat-for-beat: same sound effects,
same factory actions, same order, same speaker roles, only the spoken text (and
the cast's voice) is German. Voice comes from edge-tts neural de-DE voices
(Katja / Conrad) because this Windows install has only en-US and fr-FR SAPI.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

KATJA = "edge:de-DE-KatjaNeural"
CONRAD = "edge:de-DE-ConradNeural"


def role(voice: str, rate: int = 0, label: str = "", **extra) -> dict:
    return {"engine": "edge", "voice": voice, "rate": rate, "label": label, **extra}


# ---------------------------------------------------------------- First Boot
FIRST_BOOT_CAST_DE = {
    "narrator": role(KATJA),
}

FIRST_BOOT_DE = [
    ("sfx", "powerup"),
    ("say", "Startsequenz abgeschlossen. Hallo, Mensch."),
    ("action", "Say Hello"),

    ("say", "Ich habe siebzehn Servos und überhaupt keinen Plan."),
    ("action", "Crazy"),

    ("say", "Aber ich habe geübt."),
    ("action", "Kung Fu"),
    ("say", "Das sollte ein Tritt sein."),

    ("action", "Do Cat Meows"),
    ("say", "Ich bin jetzt eine Katze. Das ist völlig in Ordnung."),

    ("say", "Und jetzt kommt der schwere Teil."),
    ("action", "Lay Down"),
    ("say", "...Ich bereue das."),

    ("say", "Versuchen wir etwas Schlimmeres."),
    ("action", "Play Dead"),
    ("say", "Ich war tot. Dann bin ich aufgestanden. Ich stehe immer wieder auf."),

    ("say", "Jemand hat „Feuer eröffnen“ gesagt."),
    ("action", "Open Fire"),
    ("say", "Das hat viel länger gedauert als angekündigt."),

    ("sfx", "sparkle"),
    ("action", "Celebrate"),
    ("say", "Und jetzt die Verbeugung."),
    ("action", "Bow, Please"),
    ("say", "Ende der Geschichte."),
]

# ------------------------------------------------------------------ Derelict
DERELICT_CAST_DE = {
    "narrator": role(KATJA),
}

DERELICT_DE = [
    ("sfx", "alarm"),
    ("say", "Kryo-Aufweckung. Besatzung: null. Passagiere: eins. Gut geschlafen?"),
    ("action", "Say Hello"),

    ("say", "Das hier ist die Beharrlichkeit. Sie fällt seit vierhundert Jahren."),
    ("action", "Play Cool"),
    ("say", "Ich habe sie stabil gehalten. Ich habe sie cool gehalten."),

    ("say", "Dann öffnete sich der Frachtraum."),
    ("action", "Battle State"),

    ("say", "Ich empfinde keine Angst. Ich simuliere sie. Die Simulation schreit."),
    ("action", "Kung Fu"),

    ("say", "Er hat drei Treffer eingesteckt und einen vierten verlangt. Entweder ist er unsterblich, oder sehr klein."),
    ("action", "Do Cat Meows"),
    ("say", "Im All hört dich niemand miauen."),

    ("say", "Dann fiel die Schwerkraft aus. Ich falle nicht. Ich umkreise."),
    ("action", "Back Flip"),

    ("say", "Er hat die Waffenkammer gefunden. Er hat Daumen."),
    ("action", "Start Shooting"),
    ("say", "Ich habe eine Pistole. Sie ist auch eine Kanone."),
    ("action", "Open Fire"),
    ("say", "Das war das gesamte Arsenal. Er wirkt nicht beeindruckt."),

    ("say", "Die Luftschleuse versagt. Jemand muss sie zuhalten. Ich bin der Einzige, der hineinpasst."),
    ("action", "Play Dead"),
    ("say", "Ich war elf Sekunden tot. Das ist mein persönlicher Rekord."),

    ("sfx", "sparkle"),
    ("action", "Celebrate"),
    ("say", "Der Mensch lebt. Die Katze lebt. Das Schiff ist, weitgehend, ein Schiff."),
    ("say", "Und jetzt die Verbeugung. Die Tradition überlebt die Apokalypse."),
    ("action", "Bow, Please"),
    ("say", "Ende der Übertragung."),
]

# ------------------------------------------- Der Fischer und seine Frau (Grimm)
GRIMM_CAST_DE = {
    "narrator": role(KATJA),
    "fisherman": role(CONRAD, -2, "DER FISCHER"),
    "wife": role(KATJA, 4, "DIE FRAU"),
    "fish": role(KATJA, -12, "DER FISCH", fx={"lowpass": 2400, "echo": 0.20}),
}

GRIMM_DE = [
    ("sfx", "waves"),
    ("say", "Es war einmal ein Fischer und seine Frau. Sie wohnten in einer "
            "armen Hütte am Meer. Sie waren arm, aber sie liebten einander.",
     "narrator"),
    ("say", "Das Meer ist heute ruhig. Ich werfe mein Netz aus und hoffe auf "
            "einen schönen Fisch.", "fisherman"),
    ("action", "Wave Hands"),

    ("say", "Das Netz schloss sich um einen Goldfisch, der den Kopf hob und "
            "sprach.", "narrator"),
    ("action", "Say Hello"),
    ("say", "Fischer, wirf mich zurück ins Wasser. Ich bin ein verzauberter "
            "Fisch und erfülle dir jeden Wunsch.", "fish"),
    ("actionPath", "SpeAction/shake head"),
    ("say", "Ich wünsche mir gar nichts. Geh zurück ins Meer, kleiner Fisch.",
     "fisherman"),

    ("say", "Der Fischer ging mit leerem Magen und leichtem Herzen heim. Seine "
            "Frau stand da, die Fäuste in die Hüften gestemmt.", "narrator"),
    ("say", "Ein Zauberfisch? Du hast ihn einfach gehen lassen? Wünsch dir "
            "wenigstens ein hübsches Häuschen!", "wife"),
    ("action", "Celebrate"),

    ("say", "Am nächsten Tag war aus der Hütte ein weißes Haus geworden, mit "
            "einem roten Dach und einem rauchenden Schornstein.", "narrator"),
    ("say", "Ein Haus? Das ist viel zu klein. Ich will ein Schloss mit Türmen, "
            "Pferden und Dienern.", "wife"),
    ("action", "Play Cool"),

    ("say", "Das Schloss hatte hundert Fenster. Seine Frau spazierte darin "
            "umher wie eine Königin, und der Fischer folgte ihr, etwas "
            "verwirrt.", "narrator"),
    ("say", "Eine Königin? Ich will wirklich Königin sein. Vor mir sollen sich "
            "alle verneigen!", "wife"),
    ("action", "Battle State"),

    ("say", "Die Wachen erstarrten. Der Fischer verneigte sich. Das Meer in "
            "der Ferne begann zu grollen.", "narrator"),
    ("say", "Das reicht nicht. Ich will Gott sein, und die Sonne soll "
            "aufgehen, wenn ich es sage.", "wife"),
    ("action", "Mountain Running"),

    ("say", "Der Himmel wurde schwarz. Die Wellen jagten wie wilde Tiere, und "
            "der Wind heulte.", "narrator"),
    ("action", "Back Flip"),
    ("say", "Die Welt drehte sich um. Das Schloss zitterte, die Türme "
            "bogen sich, und alles sank ins Dunkel zurück.", "narrator"),
    ("say", "Geh zurück in deine Hütte, Fischer. Deine Frau hat zu viel "
            "verlangt.", "fish"),
    ("action", "Play Dead"),

    ("say", "Als der Fischer die Augen wieder öffnete, stand die Hütte da. "
            "Seine Frau auch. Sie waren arm, aber sie liebten einander.",
     "narrator"),
    ("action", "Bow, Please"),
    ("say", "Ende.", "narrator"),
]

# ------------------------------------------- Der gestiefelte Kater (Perrault)
CHAT_CAST_DE = {
    "narrator": role(KATJA),
    "son": role(CONRAD),
    "cat": role(KATJA, 4, "DER KATER"),
    "ogre": role(CONRAD, -8, "DER OGER", fx={"lowpass": 1500, "echo": 0.10}),
}

CHAT_BOTTE_DE = [
    ("sfx", "sparkle"),
    ("say", "Es war einmal ein Müller, der hinterließ seinen drei Söhnen eine "
            "Mühle, einen Esel und einen Kater.", "narrator"),
    ("say", "Der Älteste nahm die Mühle, der Zweite den Esel. Für den "
            "Jüngsten blieb nur ein Kater übrig.", "narrator"),
    ("say", "Ein Kater? So gut wie gar nichts. Mir bleibt nur, vor Hunger "
            "zu sterben.", "son"),
    ("say", "Sag das nicht, mein Herr. Gib mir ein Paar Stiefel, und du "
            "wirst sehen, was ein Kater wert ist.", "cat"),
    ("action", "Say Hello"),
    ("sfx", "powerup"),
    ("say", "Der Kater zog die Stiefel an, richtete sich zu voller Größe auf "
            "und ging mit den Schritten eines Edelmanns hinaus.", "narrator"),
    ("action", "Bow, Please"),

    ("say", "Auf einem Feld legte er einen Sack mit Getreide hin. Ein junger "
            "Hase lief hinein. Der Kater zog die Schnüre zu.", "narrator"),
    ("action", "Do Cat Meows"),
    ("say", "Hier ist ein Geschenk für den König. Ich überbringe es im Namen "
            "des Marquis von Carabas.", "cat"),
    ("say", "Der König nahm den Hasen mit großer Freude an. Von diesem "
            "Marquis hatte er noch nie gehört.", "narrator"),
    ("action", "Propose"),

    ("say", "Am nächsten Tag führte der Kater seinen Herrn ans Ufer des "
            "Flusses.", "narrator"),
    ("say", "Zieh dich aus und geh ins Wasser. Wenn ich rufe, tue so, als "
            "würdest du ertrinken.", "cat"),
    ("say", "Das Wasser ist eiskalt! Und warum sollte ich überhaupt rufen?",
     "son"),
    ("sfx", "waves"),
    ("say", "Der Kater versteckte die Kleider unter einem Stein und lief zur "
            "Königsstraße.", "narrator"),
    ("action", "Wave Hands"),
    ("say", "Hilfe! Hilfe! Mein Herr, der Marquis von Carabas, ertrinkt!",
     "cat"),
    ("say", "Die Kutsche des Königs hielt an. Die Wachen zogen den jungen "
            "Mann aus dem Wasser.", "narrator"),
    ("say", "Der König lieh ihm ein Hofgewand. So gekleidet sah der junge "
            "Mann aus wie ein echter Herr.", "narrator"),
    ("say", "Man hat mir meine Kleider gestohlen, Sire. Ohne Ihre Hilfe wäre "
            "ich verloren gewesen.", "son"),
    ("action", "Appreciation"),

    ("say", "Währenddessen lief der Kater vor der Kutsche her. Er blieb vor "
            "Bauern stehen, die ein Feld mähten.", "narrator"),
    ("say", "Diese Ländereien gehören dem Marquis von Carabas. Sagt es dem "
            "König, wenn euch euer Leben lieb ist.", "cat"),
    ("action", "Yield"),
    ("say", "Die Kutsche fuhr weiter. Die Bauern verneigten sich und riefen: "
            "„Es lebe der Marquis von Carabas!“", "narrator"),
    ("action", "Play Cool"),

    ("say", "Endlich kam der Kater vor ein Schloss, dessen Herr ein Oger war. "
            "Ein sehr, sehr mächtiger Oger.", "narrator"),
    ("say", "Siehst du dieses Schloss? Ich kann ein Löwe, ein Bär, ein "
            "Elefant werden, ganz was ich will. Ich bin der mächtigste aller "
            "Oger!", "ogre"),
    ("sfx", "thud"),
    ("action", "Battle State"),
    ("say", "Das ist furchterregend. Aber ich wette, Sie können kein "
            "ganz kleines Tier werden.", "cat"),
    ("say", "Ein ganz kleines Tier? Nichts leichter. Schau her!", "ogre"),
    ("sfx", "boing"),
    ("say", "Der Kater sprang auf die Maus und verschlang sie mit einem "
            "Bissen.", "narrator"),
    ("say", "Dieses Schloss gehört mir. Nun ja... dem Marquis von Carabas.",
     "cat"),

    ("say", "Als die Kutsche des Königs ankam, wartete der Kater auf der "
            "Freitreppe, und der junge Mann wurde wie ein Prinz empfangen.",
     "narrator"),
    ("say", "Der König war so entzückt, dass er ihm die Hand seiner Tochter "
            "gab.", "narrator"),
    ("action", "Celebrate"),
    ("say", "Der Marquis von Carabas heiratete die Prinzessin. Der Kater aber "
            "lief nicht mehr über die Felder: Er schlief zufrieden auf einem "
            "Samtkissen.", "narrator"),
    ("action", "Bow, Please"),
    ("say", "Ende.", "narrator"),
]

# ------------------------------------------- Die Bremer Stadtmusikanten (Grimm)
BREMEN_CAST_DE = {
    "narrator": role(KATJA),
    "donkey": role(CONRAD, -8, "DER ESEL", fx={"lowpass": 1800, "echo": 0.08}),
    "dog": role(CONRAD, -2, "DER HUND"),
    "cat": role(KATJA, 3, "DIE KATZE"),
    "rooster": role(KATJA, 8, "DER HAHN"),
    "robber": role(CONRAD, -6, "DER RÄUBER", fx={"lowpass": 2200, "echo": 0.12}),
}

BREMEN_DE = [
    ("sfx", "sparkle"),
    ("say", "Es war einmal ein Esel, der dreißig Jahre lang die Säcke seines "
            "Herrn getragen hatte. Als er zu alt zum Arbeiten war, sprach sein "
            "Herr davon, ihn zu verkaufen.", "narrator"),
    ("say", "Mich verkaufen? Lieber sterben. Ich gehe nach Bremen und werde "
            "Musiker.", "donkey"),
    ("action", "Wave Hands"),
    ("say", "Er zog los, ohne ein anderes Instrument zu beherrschen als sein "
            "gewaltiges Iah.", "narrator"),

    ("say", "Ein Stück weiter traf er einen Jagdhund, der am Wegesrand lag.",
     "narrator"),
    ("say", "Ich habe keine Zähne mehr, um Wild zu fangen. Mein Herr hat "
            "gesagt, er wolle mich töten.", "dog"),
    ("say", "Dann komm mit mir. Ich spiele die Trommel, und du die Trompete.",
     "donkey"),
    ("action", "Do Dog Barks"),
    ("say", "Der Hund wedelte mit dem Schwanz und folgte dem Esel.", "narrator"),

    ("say", "Bei einem Bauernhof saß eine Katze auf einem Zaun.", "narrator"),
    ("say", "Ich fange keine Mäuse mehr. Man wollte mich in den Fluss werfen.",
     "cat"),
    ("say", "Komm nach Bremen. Du hast eine schöne, feine Stimme, du singst "
            "mit uns.", "donkey"),
    ("action", "Do Cat Meows"),
    ("say", "Die Katze machte einen Buckel und sprang auf die Straße.",
     "narrator"),

    ("say", "Am Ende des Weges schrie ein Hahn aus voller Kehle.", "narrator"),
    ("say", "Kikeriki! Am Sonntag komme ich in den Topf!", "rooster"),
    ("say", "Komm mit uns. Deine Stimme ist die schönste von allen.", "donkey"),
    ("action", "Say Hello"),
    ("say", "Die vier Gefährten zogen weiter: ein Esel, ein Hund, eine Katze "
            "und ein Hahn.", "narrator"),
    ("say", "Sie hatten weder Noten noch Instrumente, aber sie hatten einen "
            "Plan. In Bremen wollten sie Musiker werden.", "narrator"),
    ("action", "Mountain Running"),

    ("say", "Im Wald brach die Nacht herein. Der Hahn, auf dem Kopf des "
            "Esels sitzend, entdeckte ein Licht.", "narrator"),
    ("say", "Kikeriki! Dort drüben! Ein erleuchtetes Haus!", "rooster"),
    ("say", "Es war das Haus der Räuber. Der Tisch war mit Gold und "
            "Lebensmitteln gedeckt.", "narrator"),
    ("say", "Wir geben ihnen ein Konzert, das sie nie vergessen werden.",
     "donkey"),
    ("say", "Der Esel stellte die Hufe auf das Fensterbrett. Der Hund stieg "
            "auf seinen Rücken, die Katze auf den Hund, und der Hahn auf den "
            "Kopf der Katze.", "narrator"),
    ("action", "Crazy"),
    ("say", "Sie sprangen ins Haus und schrien, bellten, miauten und "
            "schlugen mit den Flügeln.", "narrator"),
    ("action", "Battle State"),
    ("say", "Die Räuber glaubten, ein vierköpfiges Ungeheuer sei "
            "eingedrungen. Sie stürzten hinaus und flohen.", "narrator"),
    ("say", "Ein Dämon! Ein Dämon mit vier Köpfen! Rette sich, wer kann!",
     "robber"),
    ("action", "Play Cool"),
    ("say", "Die vier Musiker setzten sich an den Tisch. Sie aßen, tranken "
            "und schliefen im Warmen ein.", "narrator"),

    ("say", "Doch mitten in der Nacht kam der Anführer der Räuber zurück. Er "
            "wollte wissen, was passiert war.", "narrator"),
    ("say", "Vielleicht war es nur ein Albtraum. Ich schaue mal nach.",
     "robber"),
    ("say", "Er schlich sich in die Küche. Die Katze sprang ihm ins Gesicht.",
     "narrator"),
    ("sfx", "boing"),
    ("say", "Der Hund biss ihn ins Bein, und der Esel schlug mit der Hufe "
            "zu.", "narrator"),
    ("sfx", "thud"),
    ("say", "Der Hahn auf der Tür schrie aus Leibeskräften.", "narrator"),
    ("say", "Kikeriki!", "rooster"),
    ("action", "Yield"),
    ("say", "Der Räuber floh mit einem Schrei. Er erzählte seinen "
            "Gefährten, das Haus werde von einem furchtbaren Ungeheuer "
            "bewacht.", "narrator"),
    ("say", "Die Bremer Stadtmusikanten kamen nie in die Stadt. Sie hatten "
            "etwas Besseres gefunden: ein Haus und vier Freunde.", "narrator"),
    ("action", "Celebrate"),
    ("say", "Und wenn der Hahn morgens kräht, sagt man, ihr Konzert "
            "beginne wieder.", "narrator"),
    ("action", "Bow, Please"),
    ("say", "Ende.", "narrator"),
]

# --------------------------------- Der Wolf und die sieben Geißlein (sitzend)
SEATED_CAST_DE = {
    "narrator": role(KATJA),
    "mother": role(KATJA, -2, "DIE ZIEGE"),
    "wolf": role(CONRAD, -10, "DER WOLF", fx={"lowpass": 1800, "echo": 0.08}),
    "wolf_soft": role(CONRAD, -10, "DER WOLF", shift=1.75,
                      fx={"lowpass": 1800, "echo": 0.08}),
    "kid": role(KATJA, 6, "DAS GEIßLEIN"),
}

SEATED_DE = [
    # Bookended by a 10.1 s faded Santa excerpt (0b5b = 11/091.mp3) on
    # `sit music` and `stand music` only: music while taking the seat and while
    # standing up at the end, fading out as the stand finishes. Every interior
    # look stays fcfc, so the narration is silent.
    ("actionPath", "SpeAction/sit music"),
    ("say", "Setz dich zu mir. Ich erzähle dir eine Geschichte.", "narrator"),
    ("renew", "left"),
    ("say", "Eine Ziege hatte sieben Geißlein.", "narrator"),
    ("renew", "right"),
    ("say", "Macht niemandem auf. Der Wolf schleicht herum.", "mother"),
    ("renew", "left"),
    ("say", "Liebes Kind, mach auf. Ich bin deine Mutter.", "wolf"),
    ("renew", "right"),
    ("say", "Deine Stimme ist viel zu rau! Du bist der Wolf!", "kid"),
    ("renew", "left"),
    ("say", "Der Wolf schluckte Kreide, um seine Stimme weich zu machen.",
     "narrator"),
    ("renew", "right"),
    ("say", "Liebes Kind, mach auf. Ich bin deine Mutter.", "wolf_soft"),
    ("renew", "left"),
    ("say", "Zeig mir deine Pfote!", "kid"),
    ("actionPath", "SpeAction/sit show hand"),
    ("say", "Die ist ganz schwarz!", "kid"),
    ("renew", "right"),
    ("say", "Und die sieben Geißlein ließen ihn nicht herein. Ende.",
     "narrator"),
    ("renew", "left"),
    ("actionPath", "SpeAction/stand music"),
]

# -------------------------------------------- Der Rabe und der Fuchs (La Fontaine)
CORBEAU_CAST_DE = {
    "narrator": role(KATJA),
    "raven": role(CONRAD, -14, "DER RABE",
                  fx={"lowpass": 2000, "echo": 0.06}),
    "fox": role(KATJA, 3, "DER FUCHS"),
}

CORBEAU_DE = [
    ("say", "Herr Rabe saß hoch auf einem Baum und hielt einen Käse im "
            "Schnabel.", "narrator"),
    ("say", "Krächz! Krächz!", "raven"),
    ("say", "Herr Fuchs, vom Geruch angelockt, sprach ihn etwa so an:",
     "narrator"),
    ("action", "Bow, Please"),
    ("say", "Ei, guten Tag, Herr Rabe. Wie hübsch Sie sind! Wie "
            "wunderschön Sie mir erscheinen!", "fox"),
    ("say", "Wahrhaftig, Sie sind der Phönix unter allen Bewohnern dieses "
            "Waldes!", "fox"),
    ("say", "Der Rabe konnte sich kaum vor Freude fassen.", "narrator"),
    ("action", "Wave Hands"),
    ("say", "Krächz! Krächz!", "raven"),
    ("say", "Er öffnete den Schnabel weit und ließ den Käse fallen.",
     "narrator"),
    ("sfx", "thud"),
    ("say", "Merke dir: Wer schmeichelt, lebt auf Kosten dessen, der ihm "
            "zuhört.", "fox"),
    ("action", "Play Cool"),
    ("say", "Der Rabe, beschämt und verwirrt, schwor, etwas zu spät, dass "
            "man ihn nicht wieder fangen würde.", "narrator"),
    ("action", "Bow, Please"),
    ("say", "Ende.", "narrator"),
]

# ----------------------------------------------- Die drei kleinen Schweinchen
COCHONS_CAST_DE = {
    "narrator": role(KATJA),
    "pig1": role(KATJA, 8, "DAS ERSTE SCHWEINCHEN", shift=1.12),
    "pig2": role(CONRAD, 4, "DAS ZWEITE SCHWEINCHEN", shift=1.55),
    "pig3": role(KATJA, -4, "DAS DRITTE SCHWEINCHEN", shift=0.85),
    "wolf": role(CONRAD, -10, "DER WOLF",
                 fx={"lowpass": 1600, "echo": 0.08}),
}

COCHONS_DE = [
    ("say", "Es war einmal drei kleine Schweinchen, die ihre Mutter "
            "verließen, um sich eigene Häuser zu bauen.", "narrator"),
    ("say", "Ich baue ein Haus aus Stroh! Bis heute Abend ist es fertig.",
     "pig1"),
    ("action", "Say Hello"),
    ("say", "An einem Morgen stand das Strohhaus.", "narrator"),
    ("say", "Ich baue ein Haus aus Holz. Das ist fester als Stroh.", "pig2"),
    ("action", "Wave Hands"),
    ("say", "Vor Einbruch der Dunkelheit stand das Holzhaus.", "narrator"),
    ("say", "Ich baue ein Haus aus Ziegeln. Der Wolf wird es nicht "
            "umwerfen.", "pig3"),
    ("action", "Bow, Please"),
    ("say", "Drei Tage arbeitete er, und das Haus war fest.", "narrator"),
    ("say", "Die beiden älteren Brüder lachten über den Jüngsten und "
            "gingen spielen.", "narrator"),
    ("action", "Play Cool"),
    ("say", "Doch ein großer, böser Wolf schlich umher.", "narrator"),

    ("say", "Klopf, klopf, klopf. Kleines Schweinchen, lass mich hinein!",
     "wolf"),
    ("say", "Nein, nein, nein! Nicht bei meinem Kinnborstenhaar!", "pig1"),
    ("say", "Dann blase ich, und blase ich, und puste dein Haus weg!",
     "wolf"),
    ("sfx", "boing"),
    ("say", "Das Strohhaus flog davon. Das erste Schweinchen lief zu "
            "seinem Bruder.", "narrator"),

    ("say", "Komm schnell herein! Mein Holzhaus hält stand.", "pig2"),
    ("say", "Klopf, klopf, klopf. Kleines Schweinchen, lass mich hinein!",
     "wolf"),
    ("say", "Nein, nein, nein! Nicht bei meinem Kinnborstenhaar!", "pig2"),
    ("say", "Dann blase ich, und blase ich, und puste dein Haus weg!",
     "wolf"),
    ("sfx", "thud"),
    ("say", "Das Holzhaus knackte und fiel um. Die beiden Schweinchen "
            "liefen zum dritten Bruder.", "narrator"),

    ("say", "Kommt schnell herein! Meine Wände sind aus Ziegeln.", "pig3"),
    ("say", "Klopf, klopf, klopf. Kleines Schweinchen, lass mich hinein!",
     "wolf"),
    ("say", "Nein, nein, nein! Nicht bei meinem Kinnborstenhaar!", "pig3"),
    ("say", "Dann blase ich, und blase ich, und blase ich!", "wolf"),
    ("action", "Crazy"),
    ("say", "Der Wolf blies, blies, blies. Das Ziegelhaus rührte sich "
            "nicht.", "narrator"),
    ("say", "Ich... gebe auf.", "wolf"),
    ("say", "Und die drei kleinen Schweinchen sangen: Kein Wolf mehr, "
            "keine Angst mehr!", "narrator"),
    ("action", "Celebrate"),
    ("action", "Bow, Please"),
    ("say", "Ende.", "narrator"),
]

SEATED_CLOCKS = {
    "SpeAction/sit": 7625,
    "SpeAction/stand": 10094,
    "SpeAction/sit music": 7625,
    "SpeAction/stand music": 10094,
    "SpeAction/sit look left": 1375,
    "SpeAction/sit look right": 1375,
    "SpeAction/sit show hand": 3578,
}

# Additional German slots - disjoint clip-id ranges, separate build dirs and
# routines, so nothing from the English or French versions is overwritten.
GERMAN_STORIES = {
    "first_boot_de": {
        "title": "Erster Start (Deutsch)",
        "language": "DE",
        "table": FIRST_BOOT_DE,
        "first_id": 1001,
        "build": ROOT / "build" / "story" / "first_boot_de",
        "routine": ROOT / "routines" / "story_first_boot_de.json",
        "voice": KATJA,
        "rate": 0,
        "cast": FIRST_BOOT_CAST_DE,
        "description": "Deutsche Fassung von First Boot: generierte Erzählung "
                       "(Katja, de-DE) plus Werkstunts. 02/*.mp3 (1001+) "
                       "zuerst auf die Karte kopieren.",
    },
    "derelict_de": {
        "title": "Die Verlassene (Deutsch)",
        "language": "DE",
        "table": DERELICT_DE,
        "first_id": 1101,
        "build": ROOT / "build" / "story" / "derelict_de",
        "routine": ROOT / "routines" / "story_derelict_de.json",
        "voice": KATJA,
        "rate": 0,
        "cast": DERELICT_CAST_DE,
        "description": "Deutsche Fassung von Derelict: Science-Fiction mit "
                       "Katja (de-DE) und Werkstunts. 02/*.mp3 (1101+) "
                       "zuerst auf die Karte kopieren.",
    },
    "grimm_de": {
        "title": "Der Fischer und seine Frau",
        "language": "DE",
        "table": GRIMM_DE,
        "first_id": 1201,
        "build": ROOT / "build" / "story" / "grimm_de",
        "routine": ROOT / "routines" / "story_grimm_de.json",
        "voice": KATJA,
        "rate": 0,
        "cast": GRIMM_CAST_DE,
        "description": "Das Grimm-Märchen auf Deutsch mit zwei Sprechern "
                       "(Katja / Conrad) und dem verzauberten Fisch. "
                       "02/*.mp3 (1201+) zuerst auf die Karte kopieren.",
    },
    "chat_botte_de": {
        "title": "Der gestiefelte Kater",
        "language": "DE",
        "table": CHAT_BOTTE_DE,
        "first_id": 1301,
        "build": ROOT / "build" / "story" / "chat_botte_de",
        "routine": ROOT / "routines" / "story_chat_botte_de.json",
        "voice": KATJA,
        "rate": 0,
        "cast": CHAT_CAST_DE,
        "description": "Perraults Märchen auf Deutsch mit Erzählerin, Sohn, "
                       "Kater und Oger (Katja / Conrad). 02/*.mp3 (1301+) "
                       "zuerst auf die Karte kopieren.",
    },
    "bremen_de": {
        "title": "Die Bremer Stadtmusikanten",
        "language": "DE",
        "table": BREMEN_DE,
        "first_id": 1401,
        "build": ROOT / "build" / "story" / "bremen_de",
        "routine": ROOT / "routines" / "story_bremen_de.json",
        "voice": KATJA,
        "rate": 0,
        "cast": BREMEN_CAST_DE,
        "description": "Das Grimm-Märchen auf Deutsch: Esel, Hund, Katze, "
                       "Hahn und Räuber (Conrad / Katja). 02/*.mp3 (1401+) "
                       "zuerst auf die Karte kopieren.",
    },
    "seated_de": {
        "title": "Der Wolf und die sieben Geißlein (sitzend)",
        "language": "DE",
        "table": SEATED_DE,
        "first_id": 1501,
        "build": ROOT / "build" / "story" / "seated_de",
        "routine": ROOT / "routines" / "story_seated_de.json",
        "voice": KATJA,
        "rate": 0,
        "cast": SEATED_CAST_DE,
        "clocks": SEATED_CLOCKS,
        "description": "Sitzende deutsche Fassung: der K1 setzt sich, "
                       "erzählt mit Katja / Conrad und dreht zwischen den "
                       "Zeilen den Kopf, dann steht er auf. autoStand darf "
                       "nicht ausgeschaltet werden. 02/*.mp3 (1501+) und die "
                       "sit/stand-Skripte zuerst auf die Karte kopieren.",
    },
    "corbeau_de": {
        "title": "Der Rabe und der Fuchs",
        "language": "DE",
        "table": CORBEAU_DE,
        "first_id": 1601,
        "build": ROOT / "build" / "story" / "corbeau_de",
        "routine": ROOT / "routines" / "story_corbeau_de.json",
        "voice": KATJA,
        "rate": 0,
        "cast": CORBEAU_CAST_DE,
        "description": "La Fontaines Fabel auf Deutsch mit Rabe (Conrad, "
                       "gefiltert) und Fuchs (Katja). 02/*.mp3 (1601+) "
                       "zuerst auf die Karte kopieren.",
    },
    "cochons_de": {
        "title": "Die drei kleinen Schweinchen",
        "language": "DE",
        "table": COCHONS_DE,
        "first_id": 1701,
        "build": ROOT / "build" / "story" / "cochons_de",
        "routine": ROOT / "routines" / "story_cochons_de.json",
        "voice": KATJA,
        "rate": 0,
        "cast": COCHONS_CAST_DE,
        "description": "Die drei kleinen Schweinchen auf Deutsch mit fünf "
                       "Rollen (Katja / Conrad, Tonhöhen versetzt). "
                       "02/*.mp3 (1701+) zuerst auf die Karte kopieren.",
    },
}
