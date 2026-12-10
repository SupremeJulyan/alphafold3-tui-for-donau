"""Stable chain identity and input chemistry checks shared by editors and export."""
import gzip
import lzma
from pathlib import Path
import shlex

from af3_tui.backend.models import EntitySpec, EntityType, chain_ids


def read_input_text(path):
    path = Path(path).expanduser()
    with path.open('rb') as stream:
        magic = stream.read(6)
    if magic[:2] == b'\x1f\x8b':
        return gzip.open(path, 'rt', encoding='utf-8').read()
    if magic == b'\xfd7zXZ\x00':
        return lzma.open(path, 'rt', encoding='utf-8').read()
    if magic[:4] == b'\x28\xb5\x2f\xfd':
        try:
            import zstandard
        except ImportError as exc:
            raise ValueError('zstd input requires the zstandard package; decompress the file first') from exc
        with zstandard.open(path, 'rt', encoding='utf-8') as stream:
            return stream.read()
    return path.read_text(encoding='utf-8')


def ensure_ids(job):
    """Allocate once, reserving every imported ID before filling missing ones."""
    used = set()
    for entity in job.entities:
        if entity.ids and len(entity.ids) != entity.copies:
            raise ValueError('Chain ID count must match copies')
        for value in entity.ids:
            if value in used:
                raise ValueError('Duplicate chain ID: ' + value)
            used.add(value)
    available = iter(chain_ids(sum(e.copies for e in job.entities) + len(used)))
    for entity in job.entities:
        if not entity.ids:
            entity.ids = []
            while len(entity.ids) < entity.copies:
                value = next(available)
                if value not in used:
                    entity.ids.append(value)
                    used.add(value)


def cif_components(text):
    """Read CCD scalar/loop tables, including CIF semicolon text fields."""
    tokens = []
    multiline = None
    for line in text.splitlines():
        if line.startswith(';'):
            if multiline is None:
                multiline = [line[1:]]
            else:
                tokens.append('\0' + '\n'.join(multiline))
                multiline = None
            continue
        if multiline is not None:
            multiline.append(line)
            continue
        lexer = shlex.shlex(line, posix=False)
        lexer.whitespace_split = True
        lexer.commenters = '#'
        for token in lexer:
            tokens.append('\0' + token[1:-1] if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'" else token)
    if multiline is not None:
        raise ValueError('Unterminated CIF text field')
    blocks = {}
    current = None
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token.lower().startswith('data_'):
            current = {}
            if token[5:] in blocks:
                raise ValueError('Duplicate CIF data block: ' + token[5:])
            blocks[token[5:]] = current
            index += 1
        elif current is None:
            raise ValueError('CCD must start with a data_ block')
        elif token == 'loop_':
            index += 1
            keys = []
            while index < len(tokens) and tokens[index].startswith('_'):
                keys.append(tokens[index]); index += 1
            if not keys:
                raise ValueError('CIF loop has no columns')
            values = []
            while index < len(tokens) and not tokens[index].startswith(('_', 'data_')) and tokens[index] not in ('loop_', 'stop_'):
                values.append(tokens[index].removeprefix('\0')); index += 1
            if len(values) % len(keys):
                raise ValueError('CIF loop row has the wrong number of columns')
            for offset, key in enumerate(keys):
                current[key] = values[offset::len(keys)]
            if index < len(tokens) and tokens[index] == 'stop_':
                index += 1
        elif token.startswith('_'):
            if index + 1 >= len(tokens):
                raise ValueError('CIF field has no value: ' + token)
            current[token] = [tokens[index + 1].removeprefix('\0')]
            index += 2
        else:
            raise ValueError('Unexpected CIF token: ' + token)
    return blocks


CCD_KEYS = (
    '_chem_comp.id', '_chem_comp.name', '_chem_comp.type', '_chem_comp.formula',
    '_chem_comp.mon_nstd_parent_comp_id', '_chem_comp.pdbx_synonyms', '_chem_comp.formula_weight',
    '_chem_comp_atom.comp_id', '_chem_comp_atom.atom_id', '_chem_comp_atom.type_symbol',
    '_chem_comp_atom.charge', '_chem_comp_atom.pdbx_model_Cartn_x_ideal',
    '_chem_comp_atom.pdbx_model_Cartn_y_ideal', '_chem_comp_atom.pdbx_model_Cartn_z_ideal',
    '_chem_comp_bond.atom_id_1', '_chem_comp_bond.atom_id_2',
    '_chem_comp_bond.value_order', '_chem_comp_bond.pdbx_aromatic_flag',
)


def validate_chemistry(job):
    ensure_ids(job)
    if job.user_ccd is not None and job.user_ccd_path:
        raise ValueError('Choose CCD text or a CCD file, not both')
    text = read_input_text(job.user_ccd_path) if job.user_ccd_path else job.user_ccd
    components = cif_components(text) if text else {}
    for name, block in components.items():
        missing = set(CCD_KEYS) - set(block)
        if missing:
            raise ValueError('CCD ' + name + ' missing: ' + ', '.join(sorted(missing)))
        if block['_chem_comp.id'] != [name]:
            raise ValueError('CCD data block name must match _chem_comp.id')
        atoms = block['_chem_comp_atom.atom_id']
        if not atoms or len(set(atoms)) != len(atoms):
            raise ValueError('CCD atom names must be non-empty and unique')
        if any(value != name for value in block['_chem_comp_atom.comp_id']):
            raise ValueError('CCD atom comp_id does not match the component')
        for key in ('_chem_comp_bond.atom_id_1', '_chem_comp_bond.atom_id_2'):
            if any(value not in atoms for value in block[key]):
                raise ValueError('CCD bond references an unknown atom')
    chains = {}
    for entity in job.entities:
        EntitySpec.model_validate(entity.model_dump())
        if entity.smiles and entity.component_codes:
            raise ValueError('Choose CCD components or SMILES, not both')
        for chain_id in entity.ids:
            chains[chain_id] = entity
    seen = set()
    for bond in job.bonded_atom_pairs:
        if len(bond) != 2 or bond[0] == bond[1]:
            raise ValueError('A bond must connect two different atoms')
        key = tuple(sorted(tuple(atom) for atom in bond))
        if key in seen:
            raise ValueError('Duplicate covalent bond')
        seen.add(key)
        for chain_id, position, atom in bond:
            if chain_id not in chains:
                raise ValueError('Bond references unknown chain: ' + chain_id)
            entity = chains[chain_id]
            if entity.smiles:
                raise ValueError('SMILES ligands cannot be used in covalent bonds')
            polymer = entity.entity_type in (EntityType.PROTEIN, EntityType.RNA, EntityType.DNA)
            length = len(entity.sequence) if polymer else len(entity.component_codes)
            if isinstance(position, bool) or not 1 <= position <= length or not atom.strip():
                raise ValueError('Bond residue index or atom name is invalid')
            code = entity.component_codes[position - 1] if not polymer else None
            if code in components and atom not in components[code]['_chem_comp_atom.atom_id']:
                raise ValueError('Unknown atom ' + atom + ' in CCD ' + code)
    return text


def validate_execution_compatibility(job, *, script=None):
    """Check the selected script's parser without changing JSON schema or script choice."""
    selected = script or job.af3_version
    if selected == 'hw' and any(entity.description is not None for entity in job.entities):
        raise ValueError('The HW execution script does not support entity descriptions; select BH or clear descriptions')
