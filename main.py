import os
import socket
import sys
import webbrowser

APP_HOST = 'localhost'
APP_PORT = 8080

# Only once, at user launch: NiceGUI re-runs this file as __main__ in its reload worker and on
# every page load, while our own server already holds the port. The environment variable is
# inherited by the worker process, so those re-runs skip the check.
if __name__ == '__main__' and not os.environ.get('EVOTREE_INSTANCE_CHECKED'):
    os.environ['EVOTREE_INSTANCE_CHECKED'] = '1'
    # On Windows a second instance can silently bind the same port: the browser then talks to
    # both instances at random and the UI hangs. If EvoTree already runs, just reopen it.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1)
        if s.connect_ex(('127.0.0.1', APP_PORT)) == 0:
            print(f'EvoTree is already running on http://{APP_HOST}:{APP_PORT} - opening it in the browser.')
            print('To restart EvoTree, first close the other EvoTree window.')
            webbrowser.open(f'http://{APP_HOST}:{APP_PORT}')
            sys.exit(0)

from nicegui import ui
import httpx
from datetime import datetime
import config
import styles
from search import search_protein, search_genes
from protein_gene_table import create_protein_table, create_gene_table
from sequence_selection import show_sequence_selection_form
from simple_pipeline_client import show_run_history

with ui.row().classes('w-full justify-between items-center mb-4'):
    ui.label('EvoTree').style(f'color: {config.VIOLET_COLOR}; font-size: 2rem; font-weight: bold; text-align: center;')
    
    history_btn = ui.button('📜 History', on_click=lambda: show_run_history()).classes('ml-auto')
    styles.apply_default_color(history_btn)


async def handle_search_proteins(protein_name, taxonomy_name, selected_rank):
    if not protein_name.strip():
        ui.notify('Please enter a protein name.', color='warning')
        return
    
    result = await search_protein(protein_name, taxonomy_name, selected_rank)
    if result and result['success']:
        create_protein_table()
        show_sequence_selection_form()

async def handle_search_genes(gene_name, taxonomy_name, selected_rank):
    if not gene_name.strip():
        ui.notify('Please enter a gene name.', color='warning')
        return
    
    result = await search_genes(gene_name, taxonomy_name, selected_rank)
    if result and result['success']:
        create_gene_table()
        show_sequence_selection_form()


with ui.card().classes(f'w-full border-2 border-[{config.VIOLET_COLOR}] rounded-xl shadow-lg p-6'):
    with ui.row().classes('w-full gap-4 mx-auto'):
        input_name = ui.input('Protein or Gene name*').classes('flex-grow')
        taxonomy_input = ui.input('Taxonomy name or ID').classes('flex-grow')
        rank_select = ui.select(
            options=['species', 'subspecies', 'strain'],
            label='Rank',
            value='species'
        ).classes('flex-grow')
    
    with ui.row().classes('w-full gap-4'):
        search_proteins_button = ui.button(
            'Search Proteins',
            on_click=lambda: handle_search_proteins(
                input_name.value,
                taxonomy_input.value,
                rank_select.value
            )
        ).classes('flex-1')
        styles.apply_violet_color(search_proteins_button)
        
        search_genes_button = ui.button(
            'Search Genes (mRNA)',
            on_click=lambda: handle_search_genes(
                input_name.value,
                taxonomy_input.value,
                rank_select.value
            )
        ).classes('flex-1')
        styles.apply_violet_color(search_genes_button)

config.table_container = ui.card().classes(f'w-full border-2 border-[{config.VIOLET_COLOR}] rounded-xl shadow-lg p-6')
config.table_container.set_visibility(False)

config.sequence_selection_container = ui.card().classes(f'w-full border-2 border-[{config.VIOLET_COLOR}] rounded-xl shadow-lg p-6')
config.sequence_selection_container.set_visibility(False)

config.length_distribution_container = ui.column().classes('w-full mt-4') 
config.length_distribution_container.set_visibility(False)

config.pipeline_container = ui.card().classes(f'w-full border-2 border-[{config.VIOLET_COLOR}] rounded-xl shadow-lg p-6')
config.pipeline_container.set_visibility(False)

config.run_history_container = ui.card().classes(f'w-full border-2 border-[{config.VIOLET_COLOR}] rounded-xl shadow-lg p-6')
config.run_history_container.set_visibility(False)

config.loading_spinner = ui.spinner(size='lg', color=config.VIOLET_COLOR).classes('mx-auto my-8')
config.loading_spinner.set_visibility(False)

# Search progress message (updated from search.set_status, also from worker threads)
search_status_label = ui.label('').classes('w-full text-center text-gray-600 italic')
ui.timer(0.5, lambda: search_status_label.set_text(config.search_status))



async def clear_flask_tmp():
    # Async so the UI is not frozen while the server cleans up (no time limit, as before)
    try:
        async with httpx.AsyncClient(timeout=None) as client:
            response = await client.post(f"{config.API_BASE_URL}/clear",
                                         json={"date_limit": datetime.now().strftime("%d%m%Y%H%M%S")})
        if response.status_code == 200:
            ui.notify('Server temporary files cleared', color='positive')
        else:
            ui.notify(f'Clear failed: HTTP {response.status_code}', color='negative')
    except Exception as e:
        ui.notify(f'Clear failed: {e}', color='negative')

clear_flask = ui.button('Clear Flask TMP', on_click=clear_flask_tmp).classes('mt-20')
styles.apply_default_color(clear_flask)
styles.apply_full_width(clear_flask)

# ui.run(port=8080, show=True, reload=True)

if __name__ in {"__main__", "__mp_main__"}:
    ui.run(host=APP_HOST, port=APP_PORT, show=True, reload=True, title="EvoTree")