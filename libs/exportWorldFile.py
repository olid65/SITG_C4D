"""Exporte le calage ESRI d’une image entière sur un rectangle horizontal.

Commande « géoréférencer une image calée » du menu SITG_C4D.
L’origine SITG du document est ajoutée aux coordonnées mondiales X/Z.
Identifiant de commande SITG_C4D : 1076120.
"""
import math
import os
from pathlib import Path
import tempfile

import c4d

CONTAINER_ORIGIN = 1026473


def image_path(material, document):
    """Retrouve le bitmap unique du matériau et résout les chemins de projet."""
    filenames = set()

    def visit(shader):
        while shader:
            if shader.CheckType(c4d.Xbitmap):
                name = shader[c4d.BITMAPSHADER_FILENAME]
                if name:
                    filenames.add(name)
            visit(shader.GetDown())
            shader = shader.GetNext()

    visit(material.GetFirstShader())
    if len(filenames) != 1:
        raise ValueError("Le matériau doit contenir une seule image bitmap identifiable.")
    path = Path(filenames.pop())
    candidates = [path] if path.is_absolute() else [
        Path(document.GetDocumentPath()) / "tex" / path,
        Path(document.GetDocumentPath()) / path,
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise ValueError(f"Image introuvable : {path}. Utilisez un chemin absolu ou le dossier tex du projet.")


def coefficients(corners, width, height):
    """Ordre ESRI A, D, B, E, C, F ; C/F désignent le centre du premier pixel."""
    if width <= 0 or height <= 0:
        raise ValueError("Dimensions de l’image invalides.")
    top_left = corners[(0, 0)]
    horizontal = corners[(1, 0)] - top_left
    vertical = corners[(0, 1)] - top_left
    tolerance = max(horizontal.GetLength(), vertical.GetLength(), 1) * 1e-6
    if min(horizontal.GetLength(), vertical.GetLength()) <= tolerance:
        raise ValueError("Le rectangle possède un côté de longueur nulle.")
    if abs(horizontal.y) > tolerance or abs(vertical.y) > tolerance:
        raise ValueError("Le rectangle doit être horizontal dans le plan X/Z.")
    if (corners[(1, 1)] - top_left - horizontal - vertical).GetLength() > tolerance:
        raise ValueError("Les quatre coins ne forment pas un parallélogramme.")
    if abs(horizontal.Dot(vertical)) > 1e-6 * horizontal.GetLength() * vertical.GetLength():
        raise ValueError("Les côtés de l’image doivent former un rectangle.")
    column = horizontal / width
    row = vertical / height
    center = top_left + (column + row) * 0.5
    values = (column.x, column.z, row.x, row.z, center.x, center.z)
    if not all(math.isfinite(value) for value in values):
        raise ValueError("Les coordonnées contiennent des valeurs non finies.")
    return values


def prepare(document):
    """Valide la sélection et calcule le fichier sans modifier la scène."""
    selection = document.GetActiveObjects(0)
    if len(selection) != 1:
        raise ValueError("Sélectionnez un seul objet rectangulaire.")
    obj = selection[0]
    if not obj.CheckType(c4d.Opolygon) or obj.GetPointCount() != 4 or obj.GetPolygonCount() != 1:
        raise ValueError("Cette première version attend un rectangle éditable à quatre points et un quadrangle.")
    origin = document[CONTAINER_ORIGIN]
    if not isinstance(origin, c4d.Vector):
        raise ValueError("L’origine géographique SITG du document est absente.")
    scale, unit = document[c4d.DOCUMENT_DOCUNIT].GetUnitScale()
    if unit != c4d.DOCUMENT_UNIT_M or abs(scale - 1) > 1e-9:
        raise ValueError("Le document doit utiliser une unité de 1 mètre.")

    textures = [tag for tag in obj.GetTags() if tag.CheckType(c4d.Ttexture)]
    if len(textures) != 1:
        raise ValueError("Le rectangle doit avoir un seul tag de matériau.")
    texture = textures[0]
    if texture[c4d.TEXTURETAG_PROJECTION] != c4d.TEXTURETAG_PROJECTION_UVW:
        raise ValueError("La texture doit utiliser une projection UVW.")
    for key, expected in ((c4d.TEXTURETAG_OFFSETX, 0), (c4d.TEXTURETAG_OFFSETY, 0),
                          (c4d.TEXTURETAG_LENGTHX, 1), (c4d.TEXTURETAG_LENGTHY, 1)):
        if abs(texture[key] - expected) > 1e-8:
            raise ValueError("L’image doit couvrir le rectangle entier sans décalage ni répétition.")
    material = texture[c4d.TEXTURETAG_MATERIAL]
    uvw = obj.GetTag(c4d.Tuvw)
    if material is None or uvw is None:
        raise ValueError("Le matériau ou le tag UVW est absent.")

    polygon = obj.GetPolygon(0)
    uv = uvw.GetSlow(0)
    corners = {}
    matrix = obj.GetMg()
    for key in ("a", "b", "c", "d"):
        u, v = uv[key].x, uv[key].y
        corner = (round(u), round(v))
        if corner not in ((0, 0), (1, 0), (0, 1), (1, 1)) or abs(u-corner[0]) > 1e-6 or abs(v-corner[1]) > 1e-6:
            raise ValueError("Les UV doivent correspondre aux quatre coins de l’image entière.")
        corners[corner] = obj.GetPoint(getattr(polygon, key)) * matrix + origin
    if len(corners) != 4:
        raise ValueError("Les quatre coins UV de l’image sont nécessaires.")

    image = image_path(material, document)
    bitmap = c4d.bitmaps.BaseBitmap()
    result, _ = bitmap.InitWith(str(image))
    if result != c4d.IMAGERESULT_OK:
        raise ValueError(f"Impossible de lire les dimensions de l’image : {image}")
    width, height = bitmap.GetSize()
    return image.with_suffix(".wld"), coefficients(corners, width, height)


def write_world_file(path, values, overwrite=False):
    """Évite de laisser un fichier incomplet et protège les fichiers existants."""
    content = "".join(f"{value:.15f}\n" for value in values)
    if not overwrite:
        with path.open("x", encoding="ascii", newline="\n") as stream:
            stream.write(content)
        return
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="ascii", newline="\n",
                                         dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
        os.replace(temporary, path)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


def main():
    try:
        path, values = prepare(c4d.documents.GetActiveDocument())
        overwrite = path.exists()
        if overwrite and not c4d.gui.QuestionDialog(f"Remplacer le fichier existant ?\n{path}"):
            return
        write_world_file(path, values, overwrite)
        c4d.gui.MessageDialog(f"Fichier de géoréférencement créé :\n{path}")
    except (ValueError, OSError, RuntimeError) as error:
        c4d.gui.MessageDialog(f"Export WLD impossible.\n{error}")


if __name__ == "__main__":
    main()
