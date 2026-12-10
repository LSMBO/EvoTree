from nicegui import ui
import config

def download_file_from_server(file):
    ui.download(f"{config.API_BASE_URL}/download?file={file}")
