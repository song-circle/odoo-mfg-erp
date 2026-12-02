{
    'name': 'Korea UI: business registration number, VAT-exclusive prices, Korean tax names',
    'version': '19.0.1.0.0',
    'category': 'Localization',
    'summary': 'Small Korean usability fixes on top of l10n_kr',
    'description': """
* Partner tax ID is labelled and formatted as a Korean business registration number (000-00-00000).
* Company prices are VAT-exclusive (B2B quotations), set at install time while no accounting exists yet.
* Main Korean tax names shown in Korean (10% TI -> 10% 세금계산서 ...).
""",
    'depends': ['l10n_kr', 'sale'],
    'post_init_hook': '_post_init',
    'author': 'song-circle',
    'license': 'LGPL-3',
    'installable': True,
}
