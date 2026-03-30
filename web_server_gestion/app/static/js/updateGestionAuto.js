document.addEventListener('DOMContentLoaded', function() {
    // Fonction pour mettre à jour l'état du bouton
    function updateButtonState(isEnabled) {
        const button = document.getElementById('autoGestionButton');
        if (isEnabled) {
            button.textContent = 'Désactiver l\'Auto Gestion';
            button.classList.remove('btn-danger');
            button.classList.add('btn-success');
        } else {
            button.textContent = 'Mettre en service l\'Auto Gestion';
            button.classList.remove('btn-success');
            button.classList.add('btn-danger');
        }
    }

    // Fonction pour obtenir l'état actuel d'auto-gestion depuis le serveur
    function fetchAutoGestionStatus() {
        fetch('/get_auto_gestion_status')
            .then(response => response.json())
            .then(data => {
                if (data.auto_gestion !== undefined) {
                    updateButtonState(data.auto_gestion === 1);
                } else {
                    console.error('Erreur lors de la récupération de l\'état d\'auto-gestion.');
                }
            })
            .catch(error => {
                console.error('Erreur:', error);
            });
    }

    // Gérer le clic sur le bouton "Confirmer" dans la modale
    document.getElementById('confirmAutoGestion').addEventListener('click', function() {
        const button = document.getElementById('autoGestionButton');
        const isEnabled = button.textContent.includes('Mettre en service l\'Auto Gestion');

        fetch('/update_auto_gestion', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({ auto_gestion: isEnabled ? 1 : 0 })
        })
        .then(response => response.json())
        .then(data => {
            if (data.success) {
                // Fermer la fenêtre modale
                $('#autoGestionModal').modal('hide');

                // Recharger la page après fermeture de la modale
                setTimeout(function() {
                    location.reload();  // Recharge la page
                }, 300); // Attendre un court délai pour s'assurer que la modale se ferme avant de recharger
            } else {
                alert('Une erreur s\'est produite.');
            }
        })
        .catch(error => {
            console.error('Erreur:', error);
        });
    });

    // Initialiser l'état du bouton à partir du serveur
    fetchAutoGestionStatus();
});